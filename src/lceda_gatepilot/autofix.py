"""Closed-loop .eprj3 incremental autofix and regression verification engine (ADR-001)."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .dfm_engine import (
    DfmReport,
    RuleProfile,
    _pad_mask_layers,
    run_dfm_checks,
)
from .eda_bridge import EdaBridge, EdaBridgeError, ValidationReport
from .eprj3_parser import MIL_TO_MM, merge_logical_scopes, parse_eprj3_project, parse_v3_file
from .geometry import (
    bbox_of_points,
    bboxes_overlap,
    dist_polygon_to_polygon,
    pad_polygon,
    point_in_polygon,
    text_bbox_polygon,
)
from .models import ProjectSnapshot, V3DocScope


GATEPILOT_MARKER = ".gatepilot_out"


@dataclass
class FixAction:
    rule_id: str
    target: str
    action_type: str  # move_silk | move_to_document_layer | update_bom_attr | create_bom_attr
    file_path: str
    doc_uuid: str
    record_id: str
    old_ticket: int
    new_ticket: int
    before: dict[str, Any]
    after: dict[str, Any]


@dataclass
class RegressionDiff:
    source_dir: str
    output_dir: str
    verdict_before: str
    verdict_after: str
    block_before: int
    block_after: int
    warn_before: int
    warn_after: int
    incomplete_before: int
    incomplete_after: int
    actions_applied: list[FixAction] = field(default_factory=list)
    skipped_items: list[str] = field(default_factory=list)
    validation_passed: bool | None = None
    validation_details: list[dict[str, Any]] = field(default_factory=list)
    electrical_invariant_ok: bool = True
    non_target_invariant_ok: bool = True
    gate_deltas: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_dir": self.source_dir,
            "output_dir": self.output_dir,
            "verdict_before": self.verdict_before,
            "verdict_after": self.verdict_after,
            "block_before": self.block_before,
            "block_after": self.block_after,
            "warn_before": self.warn_before,
            "warn_after": self.warn_after,
            "incomplete_before": self.incomplete_before,
            "incomplete_after": self.incomplete_after,
            "actions_applied": [asdict(a) for a in self.actions_applied],
            "skipped_items": self.skipped_items,
            "validation_passed": self.validation_passed,
            "validation_details": self.validation_details,
            "electrical_invariant_ok": self.electrical_invariant_ok,
            "non_target_invariant_ok": self.non_target_invariant_ok,
            "gate_deltas": self.gate_deltas,
        }


def _find_safe_silk_position(
    self_item_id: str,
    x_mm: float,
    y_mm: float,
    text: str,
    height_mm: float,
    angle_deg: float,
    origin: str,
    stroke_width_mm: float,
    layer_id: int,
    snap: ProjectSnapshot,
    openings_by_layer: dict[int, list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]]],
    prohibit_polys: list[list[tuple[float, float]]],
    silk_bboxes_with_ids: list[tuple[str, tuple[float, float, float, float]]],
) -> tuple[float, float] | None:
    """Search clean candidate anchor around original position inside board outline (excluding self_item_id)."""
    candidates = openings_by_layer.get(layer_id, [])
    step_radii = (0.6, 1.0, 1.5, 2.2, 3.0, 4.0, 6.0, 8.0)
    dirs = (
        (0.0, 1.0),
        (0.0, -1.0),
        (1.0, 0.0),
        (-1.0, 0.0),
        (0.707, 0.707),
        (-0.707, 0.707),
        (0.707, -0.707),
        (-0.707, -0.707),
    )
    outline = snap.board_outline_mm
    for r in step_radii:
        for ux, uy in dirs:
            nx = x_mm + ux * r
            ny = y_mm + uy * r
            poly = text_bbox_polygon(nx, ny, text, height_mm, angle_deg, origin=origin, stroke_width_mm=stroke_width_mm)
            if not poly:
                continue
            pb = bbox_of_points(poly)
            if outline and not all(point_in_polygon(pt, outline) for pt in poly):
                continue
            if any(bboxes_overlap(pb, ob, pad=0.05) and dist_polygon_to_polygon(poly, op) == 0.0 for ob, op in candidates):
                continue
            if any(dist_polygon_to_polygon(poly, rp) == 0.0 for rp in prohibit_polys):
                continue
            if any(sid != self_item_id and bboxes_overlap(pb, sb, pad=0.02) for sid, sb in silk_bboxes_with_ids):
                continue
            return nx, ny
    return None


def _build_v3_line(rec_type: str, rec_id: str, ticket: int, payload: dict[str, Any]) -> str:
    try:
        parsed_id = json.loads(rec_id) if rec_id.startswith("[") else rec_id
    except Exception:
        parsed_id = rec_id
    meta = json.dumps({"type": rec_type, "id": parsed_id, "ticket": ticket}, ensure_ascii=False, separators=(",", ":"))
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"{meta}||{body}|"


def _apply_insertions_per_scope(file_path: Path, insertions_by_doc_idx: dict[int, list[str]]) -> int:
    """
    精确在对应 DOCHEAD 片段末尾插入新 V3 记录，保留原文件编码 (UTF-8 / UTF-8-BOM) 与换行符风格 (\n 或 \r\n)。
    """
    if not insertions_by_doc_idx:
        return 0
    raw_bytes = file_path.read_bytes()
    has_bom = raw_bytes.startswith(b"\xef\xbb\xbf")
    newline = "\r\n" if b"\r\n" in raw_bytes else "\n"
    text = raw_bytes.decode("utf-8-sig")
    had_trailing_nl = text.endswith("\n")
    raw_lines = [ln.rstrip("\r") for ln in text.split("\n")]
    if had_trailing_nl and raw_lines and raw_lines[-1] == "":
        raw_lines = raw_lines[:-1]

    scopes = parse_v3_file(file_path)
    end_line_to_doc_idx = {sc.end_line: sc.doc_index for sc in scopes}

    inserted = 0
    new_lines: list[str] = []
    for line_no, line in enumerate(raw_lines, 1):
        new_lines.append(line)
        doc_idx = end_line_to_doc_idx.get(line_no)
        if doc_idx is not None and doc_idx in insertions_by_doc_idx:
            new_lines.extend(insertions_by_doc_idx[doc_idx])
            inserted += len(insertions_by_doc_idx[doc_idx])

    expected_total = sum(len(v) for v in insertions_by_doc_idx.values())
    if inserted != expected_total:
        raise RuntimeError(f"作用域插入行数校验失败：预期 {expected_total}，实际 {inserted} ({file_path.name})")

    out_text = newline.join(new_lines) + (newline if had_trailing_nl or inserted > 0 else "")
    out_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + out_text.encode("utf-8")
    file_path.write_bytes(out_bytes)
    return inserted


def _make_attr_id(comp_id: str, attr_key: str) -> str:
    digest = hashlib.sha1(f"{comp_id}:{attr_key}".encode("utf-8")).hexdigest()[:8]
    return f"{comp_id}_auto_{digest}"


def _build_sch_attr_payload(parent_id: str, key: str, value: str) -> dict[str, Any]:
    return {
        "x": None,
        "y": None,
        "rotation": 0,
        "color": None,
        "fontFamily": None,
        "fontSize": None,
        "fontWeight": None,
        "italic": None,
        "underline": None,
        "align": None,
        "value": value,
        "keyVisible": None,
        "valueVisible": None,
        "key": key,
        "fillColor": None,
        "parentId": parent_id,
        "fontFamily2": None,
    }


def _build_pcb_attr_payload(parent_id: str, key: str, value: str, layer_id: int = 3) -> dict[str, Any]:
    return {
        "partitionId": "",
        "groupID": 0,
        "parentId": parent_id,
        "layerId": layer_id,
        "x": None,
        "y": None,
        "key": key,
        "value": value,
        "keyVisible": False,
        "valueVisible": False,
        "fontFamily": "default",
        "fontSize": 45,
        "strokeWidth": 6,
        "bold": 0,
        "italic": 0,
        "origin": "LEFT_BOTTOM",
        "angle": 0,
        "reverse": False,
        "expansion": 0,
        "mirror": False,
        "locked": False,
        "zIndex": 1,
        "specialColor": None,
    }


def _load_bom_map(bom_map_path: str | Path | None) -> dict[str, dict[str, str]]:
    if not bom_map_path:
        return {}
    p = Path(bom_map_path)
    raw = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        return {str(k): {str(sk): str(sv) for sk, sv in v.items()} for k, v in raw.items() if isinstance(v, dict)}
    return {}


def _snapshot_non_target_pcb_records(pcb_path: Path, excluded_keys: set[tuple[str, str]]) -> dict[tuple[str, str], Any]:
    scopes = merge_logical_scopes(parse_v3_file(pcb_path), pcb_path.name)
    pcb_scope = next((sc for sc in scopes if sc.doc_type == "PCB" and not sc.deleted_doc), None)
    if pcb_scope is None:
        return {}
    return {
        k: rec.payload
        for k, rec in pcb_scope.active_records.items()
        if k not in excluded_keys and k[0] not in ("ATTR", "STRING", "LINE")
    }


def run_autofix(
    project_dir: str | Path,
    out_dir: str | Path,
    profile: RuleProfile | None = None,
    bom_map: dict[str, dict[str, str]] | str | Path | None = None,
    allow_doc_layer_fallback: bool = False,
    eda_exe: str | Path | None = None,
    run_cli_validate: bool = True,
    force_overwrite: bool = False,
) -> tuple[RegressionDiff, DfmReport, DfmReport]:
    """
    安全拷贝工程到隔离目录 `out_dir`（先在暂存区写回并完成全部门禁与 CLI 校验后再原子发布）。
    """
    src = Path(project_dir).resolve()
    dst = Path(out_dir).resolve()
    if src == dst or dst.is_relative_to(src) or src.is_relative_to(dst):
        raise ValueError(f"out_dir ({dst}) 与原工程目录 ({src}) 不得重合或互为包含目录，禁止原地修改")
    if dst.exists():
        if any(dst.iterdir()) and not (dst / GATEPILOT_MARKER).is_file() and not force_overwrite:
            raise ValueError(f"目标输出目录 {dst} 非空且非 GatePilot 产物目录；为安全拒绝删除，请换新目录或启用 force_overwrite")

    prof = profile or RuleProfile()
    prof.validate()
    snap_before = parse_eprj3_project(src)
    report_before = run_dfm_checks(snap_before, prof)

    with tempfile.TemporaryDirectory(prefix="gatepilot_stage_") as td:
        stage = Path(td) / "work"
        shutil.copytree(src, stage)

        snap_work = parse_eprj3_project(stage)
        if snap_work.replay_conflicts:
            raise RuntimeError(f"检测到 V3 同票载荷冲突，按 ADR-001 禁止自动写回：{snap_work.replay_conflicts}")

        bom_lookup = bom_map if isinstance(bom_map, dict) else _load_bom_map(bom_map)

        actions: list[FixAction] = []
        skipped: list[str] = []

        openings_by_layer: dict[int, list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]]] = {3: [], 4: []}
        for comp in snap_work.components:
            for pad in comp.pads:
                for silk_lid, exp_mm in _pad_mask_layers(pad, prof.default_solder_mask_exp_mm):
                    poly = pad_polygon(pad.x_mm, pad.y_mm, pad.width_mm, pad.height_mm, pad.angle_deg, pad.pad_type, expand_mm=exp_mm)
                    if poly:
                        openings_by_layer[silk_lid].append((bbox_of_points(poly), poly))

        prohibit_polys = [r.polygon_mm for r in snap_work.regions if r.is_rf_keepout and r.polygon_mm]
        has_doc_layer = 13 in snap_work.layers and snap_work.layers[13].use

        silk_bboxes_with_ids: dict[int, list[tuple[str, tuple[float, float, float, float]]]] = {3: [], 4: []}
        for s in snap_work.silk_items:
            if s.layer_id in (3, 4):
                if s.kind == "text_box":
                    poly = text_bbox_polygon(s.x_mm, s.y_mm, s.text, s.height_mm, s.angle_deg, origin=s.text_origin, stroke_width_mm=s.width_mm)
                    if poly:
                        silk_bboxes_with_ids[s.layer_id].append((s.item_id, bbox_of_points(poly)))
                elif s.kind == "segment":
                    silk_bboxes_with_ids[s.layer_id].append((s.item_id, bbox_of_points([(s.x_mm, s.y_mm), (s.x2_mm, s.y2_mm)])))
                elif s.kind == "polyline" and s.points_mm:
                    silk_bboxes_with_ids[s.layer_id].append((s.item_id, bbox_of_points(s.points_mm)))

        modified_keys_pcb: set[tuple[str, str]] = set()
        if snap_work.pcb_file:
            pcb_path = Path(snap_work.pcb_file)
            raw_pcb_scopes = parse_v3_file(pcb_path)
            logical_pcb_scopes = merge_logical_scopes(raw_pcb_scopes, pcb_path.name)
            pcb_scope = next((sc for sc in logical_pcb_scopes if sc.doc_type == "PCB" and not sc.deleted_doc), None)
            if pcb_scope is not None:
                next_ticket = max(sc.max_ticket for sc in raw_pcb_scopes) + 1
                pcb_inserts: dict[int, list[str]] = {}
                seen_silk_fix: set[str] = set()

                for finding in report_before.findings:
                    if finding.rule_id not in ("G1_SILK_OVER_PAD", "G3_RF_KEEPOUT"):
                        continue
                    if not finding.auto_fixable or not finding.source_id:
                        if finding.rule_id == "G1_SILK_OVER_PAD":
                            skipped.append(f"G1 封装固有/不可板级编辑丝印 {finding.target} ({finding.source_id})：保持未修改，需修库")
                        continue
                    if finding.source_id in seen_silk_fix:
                        continue
                    seen_silk_fix.add(finding.source_id)

                    origin = finding.extra.get("origin", "")
                    if origin == "board_string":
                        rec = pcb_scope.active_records.get(("STRING", finding.source_id))
                        rec_type = "STRING"
                    elif origin == "board_attr_designator":
                        rec = pcb_scope.active_records.get(("ATTR", finding.source_id))
                        rec_type = "ATTR"
                    elif origin == "board_line":
                        rec = pcb_scope.active_records.get(("LINE", finding.source_id))
                        rec_type = "LINE"
                    else:
                        rec = None
                        rec_type = ""

                    if rec is None or not isinstance(rec.payload, dict):
                        skipped.append(f"无法在 PCB 作用域定位源图元 {finding.source_id}")
                        continue

                    new_payload = dict(rec.payload)
                    if rec_type in ("STRING", "ATTR"):
                        old_x_mil = float(new_payload.get("x", 0.0) or 0.0)
                        old_y_mil = float(new_payload.get("y", 0.0) or 0.0)
                        old_lid = int(new_payload.get("layerId", 3) or 3)
                        text = str(new_payload.get("text" if rec_type == "STRING" else "value", ""))
                        font_h_mm = float(new_payload.get("fontSize", 45.0) or 45.0) * MIL_TO_MM
                        stroke_w_mm = float(new_payload.get("strokeWidth", 6.0) or 6.0) * MIL_TO_MM
                        ang = float(new_payload.get("angle", 0.0) or 0.0)
                        default_org = "LEFT_BOTTOM" if rec_type == "ATTR" else "CENTER_MIDDLE"
                        text_org = str(new_payload.get("origin") or default_org)

                        safe_pt = _find_safe_silk_position(
                            finding.source_id,
                            old_x_mil * MIL_TO_MM,
                            old_y_mil * MIL_TO_MM,
                            text,
                            font_h_mm,
                            ang,
                            text_org,
                            stroke_w_mm,
                            old_lid,
                            snap_work,
                            openings_by_layer,
                            prohibit_polys,
                            silk_bboxes_with_ids.get(old_lid, []),
                        )
                        if safe_pt is not None:
                            new_payload["x"] = round(safe_pt[0] / MIL_TO_MM, 4)
                            new_payload["y"] = round(safe_pt[1] / MIL_TO_MM, 4)
                            action_type = "move_silk"
                            before_val = {"x_mm": round(old_x_mil * MIL_TO_MM, 3), "y_mm": round(old_y_mil * MIL_TO_MM, 3), "layerId": old_lid}
                            after_val = {"x_mm": round(safe_pt[0], 3), "y_mm": round(safe_pt[1], 3), "layerId": old_lid}
                            new_poly = text_bbox_polygon(safe_pt[0], safe_pt[1], text, font_h_mm, ang, origin=text_org, stroke_width_mm=stroke_w_mm)
                            silk_bboxes_with_ids[old_lid] = [(sid, bb) for sid, bb in silk_bboxes_with_ids[old_lid] if sid != finding.source_id]
                            if new_poly:
                                silk_bboxes_with_ids[old_lid].append((finding.source_id, bbox_of_points(new_poly)))
                        elif allow_doc_layer_fallback and has_doc_layer:
                            new_payload["layerId"] = 13
                            action_type = "move_to_document_layer"
                            before_val = {"layerId": old_lid}
                            after_val = {"layerId": 13}
                        else:
                            skipped.append(f"G1 丝印 {finding.target} 周围无安全空间（未启用 DOCUMENT 层回退）")
                            continue
                    elif rec_type == "LINE" and allow_doc_layer_fallback and has_doc_layer:
                        old_lid = int(new_payload.get("layerId", 3) or 3)
                        new_payload["layerId"] = 13
                        action_type = "move_to_document_layer"
                        before_val = {"layerId": old_lid}
                        after_val = {"layerId": 13}
                    else:
                        skipped.append(f"G1/G3 图元 {finding.source_id} 暂不支持自动几何移位")
                        continue

                    t = next_ticket
                    next_ticket += 1
                    pcb_inserts.setdefault(pcb_scope.doc_index, []).append(_build_v3_line(rec_type, rec.rec_id, t, new_payload))
                    modified_keys_pcb.add((rec_type, rec.rec_id))
                    actions.append(
                        FixAction(
                            rule_id=finding.rule_id,
                            target=finding.target,
                            action_type=action_type,
                            file_path=(dst / "pcb" / pcb_path.name).as_posix(),
                            doc_uuid=pcb_scope.uuid,
                            record_id=rec.rec_id,
                            old_ticket=rec.ticket,
                            new_ticket=t,
                            before=before_val,
                            after=after_val,
                        )
                    )

                # BOM 同步修复：预先确认双端目标并按文件单调递增分配 ticket
                if bom_lookup:
                    g5_targets = [f for f in report_before.findings if f.rule_id == "G5_BOM_LCSC" and f.auto_fixable]
                    sch_scopes_cache: dict[Path, list[V3DocScope]] = {}
                    sch_next_ticket: dict[Path, int] = {}
                    sch_inserts_by_file: dict[Path, dict[int, list[str]]] = {}

                    for gf in g5_targets:
                        des = gf.target
                        comp = next((c for c in snap_work.components if c.designator == des), None)
                        if comp is None:
                            continue
                        raw_entry = (
                            bom_lookup.get(des)
                            or bom_lookup.get(comp.manufacturer_part)
                            or bom_lookup.get(comp.device_name)
                        )
                        if isinstance(raw_entry, str):
                            map_entry: dict[str, Any] = {"supplier_part": raw_entry}
                        elif isinstance(raw_entry, dict):
                            map_entry = raw_entry
                        else:
                            map_entry = {}
                        if not map_entry or not str(map_entry.get("supplier_part") or "").strip():
                            skipped.append(f"G5 器件 {des} 在 bom_map 中未找到对应立创料号")
                            continue
                        new_c = str(map_entry["supplier_part"]).strip()

                        sch_matches = [sc for sc in snap_work.sch_components if sc.designator == des]
                        if snap_work.sch_components and not sch_matches:
                            skipped.append(f"G5 器件 {des} 未能在原理图端找到匹配实体，拒绝单边写回 PCB")
                            continue

                        # 先准备原理图写回条目（覆盖同名所有子部件如 U1A/U1B）
                        pending_sch_ops: list[tuple[Path, int, str, int, dict[str, Any], str, str, str]] = []
                        for scomp in sch_matches:
                            sf = Path(scomp.source_file)
                            if sf not in sch_scopes_cache:
                                raw_ssc = parse_v3_file(sf)
                                sch_scopes_cache[sf] = merge_logical_scopes(raw_ssc, sf.name)
                                sch_next_ticket[sf] = max(sc.max_ticket for sc in raw_ssc) + 1
                            target_ssc = next(
                                (sc for sc in sch_scopes_cache[sf] if sc.doc_type == "SCH_PAGE" and ("COMPONENT", scomp.comp_id) in sc.active_records),
                                None,
                            )
                            if target_ssc is None:
                                skipped.append(f"G5 器件 {des} ({scomp.comp_id}) 无法定位原理图 SCH_PAGE 作用域，拒绝单边写回")
                                pending_sch_ops.clear()
                                break
                            ex_sch_attr = None
                            for (rt, _), r in target_ssc.active_records.items():
                                if rt == "ATTR" and isinstance(r.payload, dict) and r.payload.get("parentId") == scomp.comp_id and r.payload.get("key") == "Supplier Part":
                                    ex_sch_attr = r
                                    break
                            if ex_sch_attr and isinstance(ex_sch_attr.payload, dict):
                                snp = dict(ex_sch_attr.payload)
                                snp["value"] = new_c
                                srid = ex_sch_attr.rec_id
                                sold_t = ex_sch_attr.ticket
                                sact = "sch_update_bom_attr"
                            else:
                                snp = _build_sch_attr_payload(scomp.comp_id, "Supplier Part", new_c)
                                srid = _make_attr_id(scomp.comp_id, "Supplier Part")
                                sold_t = 0
                                sact = "sch_create_bom_attr"
                            pending_sch_ops.append((sf, target_ssc.doc_index, target_ssc.uuid, sold_t, snp, srid, sact, scomp.supplier_part))

                        if snap_work.sch_components and not pending_sch_ops:
                            continue

                        # 双方就绪后再同步写入
                        existing_pcb_attr = None
                        for (rt, _), r in pcb_scope.active_records.items():
                            if rt == "ATTR" and isinstance(r.payload, dict) and r.payload.get("parentId") == comp.comp_id and r.payload.get("key") == "Supplier Part":
                                existing_pcb_attr = r
                                break

                        t = next_ticket
                        next_ticket += 1
                        if existing_pcb_attr and isinstance(existing_pcb_attr.payload, dict):
                            np = dict(existing_pcb_attr.payload)
                            old_c = str(np.get("value") or "")
                            np["value"] = new_c
                            rid = existing_pcb_attr.rec_id
                            old_t = existing_pcb_attr.ticket
                            act_type = "update_bom_attr"
                        else:
                            np = _build_pcb_attr_payload(comp.comp_id, "Supplier Part", new_c, layer_id=3 if comp.side == "TOP" else 4)
                            rid = _make_attr_id(comp.comp_id, "Supplier Part")
                            old_c = comp.supplier_part
                            old_t = 0
                            act_type = "create_bom_attr"
                        pcb_inserts.setdefault(pcb_scope.doc_index, []).append(_build_v3_line("ATTR", rid, t, np))
                        modified_keys_pcb.add(("ATTR", rid))
                        actions.append(
                            FixAction(
                                rule_id="G5_BOM_LCSC",
                                target=des,
                                action_type=act_type,
                                file_path=(dst / "pcb" / pcb_path.name).as_posix(),
                                doc_uuid=pcb_scope.uuid,
                                record_id=rid,
                                old_ticket=old_t,
                                new_ticket=t,
                                before={"supplier_part": old_c},
                                after={"supplier_part": new_c},
                            )
                        )

                        for sf, doc_idx, doc_uuid, sold_t, snp, srid, sact, old_sc in pending_sch_ops:
                            st = sch_next_ticket[sf]
                            sch_next_ticket[sf] += 1
                            sch_inserts_by_file.setdefault(sf, {}).setdefault(doc_idx, []).append(
                                _build_v3_line("ATTR", srid, st, snp)
                            )
                            rel_sf = sf.relative_to(stage)
                            actions.append(
                                FixAction(
                                    rule_id="G5_BOM_LCSC",
                                    target=des,
                                    action_type=sact,
                                    file_path=(dst / rel_sf).as_posix(),
                                    doc_uuid=doc_uuid,
                                    record_id=srid,
                                    old_ticket=sold_t,
                                    new_ticket=st,
                                    before={"supplier_part": old_sc},
                                    after={"supplier_part": new_c},
                                )
                            )

                    for sf, inserts in sch_inserts_by_file.items():
                        _apply_insertions_per_scope(sf, inserts)

                _apply_insertions_per_scope(pcb_path, pcb_inserts)

        # 校验非修改部分语义不变性 & CLI 格式校验
        validation_passed: bool | None = None
        validation_details: list[dict[str, Any]] = []
        if run_cli_validate:
            bridge = EdaBridge(exe_path=eda_exe)
            if not bridge.exe_path:
                raise EdaBridgeError("已要求执行 CLI 校验，但未找到嘉立创 EDA CLI (请传 --skip-cli-validate 显式跳过)")
            vreports: list[ValidationReport] = bridge.validate_project(stage, lenient=False)
            validation_passed = bool(vreports) and all(vr.ok for vr in vreports)
            validation_details = [
                {"file": vr.file_path, "ok": vr.ok, "errors": vr.errors, "warnings": vr.warnings, "problems": vr.problems[:5]}
                for vr in vreports
            ]
            if not validation_passed:
                raise EdaBridgeError(f"写回后 lceda-pro format validate 校验未通过，拒绝发布：{validation_details}")

        snap_after = parse_eprj3_project(stage)
        report_after = run_dfm_checks(snap_after, prof)

        electrical_ok = (
            snap_before.nets == snap_after.nets
            and len(snap_before.tracks) == len(snap_after.tracks)
            and len(snap_before.vias) == len(snap_after.vias)
            and len(snap_before.holes) == len(snap_after.holes)
        )
        non_target_ok = True
        if snap_before.pcb_file and snap_after.pcb_file:
            b_recs = _snapshot_non_target_pcb_records(Path(snap_before.pcb_file), modified_keys_pcb)
            a_recs = _snapshot_non_target_pcb_records(Path(snap_after.pcb_file), modified_keys_pcb)
            non_target_ok = b_recs == a_recs

        # 全部校验通过后原子发布至 dst
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(stage, dst)
        (dst / GATEPILOT_MARKER).write_text("LCEDA-GatePilot generated workspace\n", encoding="utf-8")

    gate_deltas: dict[str, dict[str, Any]] = {}
    for gid in report_before.gates:
        gb = report_before.gates[gid]
        ga = report_after.gates[gid]
        gate_deltas[gid] = {
            "before": gb.status,
            "after": ga.status,
            "block_before": gb.block_count,
            "block_after": ga.block_count,
            "warn_before": gb.warn_count,
            "warn_after": ga.warn_count,
        }

    diff = RegressionDiff(
        source_dir=src.as_posix(),
        output_dir=dst.as_posix(),
        verdict_before=report_before.verdict,
        verdict_after=report_after.verdict,
        block_before=report_before.metrics["block_total"],
        block_after=report_after.metrics["block_total"],
        warn_before=report_before.metrics["warn_total"],
        warn_after=report_after.metrics["warn_total"],
        incomplete_before=report_before.metrics["incomplete_total"],
        incomplete_after=report_after.metrics["incomplete_total"],
        actions_applied=actions,
        skipped_items=skipped,
        validation_passed=validation_passed,
        validation_details=validation_details,
        electrical_invariant_ok=electrical_ok,
        non_target_invariant_ok=non_target_ok,
        gate_deltas=gate_deltas,
    )
    return diff, report_before, report_after
