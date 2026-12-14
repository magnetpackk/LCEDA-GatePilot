"""V3 .eprj3 / .esch2 / .epcb2 eventual-consistency parser and PCB 2D transformer."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from .models import (
    ComponentInfo,
    HoleInfo,
    LayerInfo,
    PadInfo,
    PourInfo,
    PourPolygon,
    ProjectSnapshot,
    RegionInfo,
    SchematicComponentSummary,
    SilkItem,
    TrackInfo,
    V3DocScope,
    V3Record,
    ViaInfo,
)

MIL_TO_MM = 0.0254
SCH_UNIT_TO_MM = 0.254  # 10 mil

KNOWN_V3_TYPES = {
    "DOCHEAD",
    "DELETE_DOC",
    "META",
    "CANVAS",
    "PRIMITIVE",
    "LAYER",
    "LAYER_PHYS",
    "ACTIVE_LAYER",
    "RULE_TEMPLATE",
    "RULE",
    "RULE_SELECTOR",
    "SILK_OPTS",
    "D3_ATTRIBUTE",
    "PREFERENCE",
    "PANELIZE",
    "NET",
    "PAD_NET",
    "FOOTPRINT_NET",
    "COMPONENT",
    "ATTR",
    "POLY",
    "PAD",
    "REGION",
    "VIA",
    "LINE",
    "ARC",
    "POUR",
    "POURED",
    "STRING",
    "FILL",
    "RECT",
    "CIRCLE",
    "ELLIPSE",
    "PIN",
    "PART",
    "WIRE",
    "ELE_PLACEHOLDER",
    "IMAGE",
    "DIMENSION",
}

BOTTOM_MIRROR_LAYER_MAP: dict[int, int] = {
    1: 2,
    2: 1,
    3: 4,
    4: 3,
    5: 6,
    6: 5,
    7: 8,
    8: 7,
    9: 10,
    10: 9,
    58: 59,
    59: 58,
}


def canonical_id(raw_id: Any) -> str:
    if isinstance(raw_id, str):
        return raw_id
    return json.dumps(raw_id, ensure_ascii=False, separators=(",", ":"))


def mirror_layer_for_bottom(layer_id: int) -> int:
    return BOTTOM_MIRROR_LAYER_MAP.get(layer_id, layer_id)


def transform_pcb_point(
    lx_mil: float,
    ly_mil: float,
    cx_mil: float,
    cy_mil: float,
    angle_deg: float,
    is_bottom: bool,
) -> tuple[float, float]:
    """
    依据 lceda-pro v4.1.126 实测契约将封装局部坐标 (mil) 变换为 PCB 板级坐标 (mm)：
    - Top (layerId=1):  p_board = t + R(+angle) * (lx,  ly)
    - Bot (layerId=2):  p_board = t + R(+angle) * (lx, -ly)
    """
    mx = lx_mil
    my = -ly_mil if is_bottom else ly_mil
    rad = math.radians(angle_deg)
    ca = math.cos(rad)
    sa = math.sin(rad)
    bx_mil = cx_mil + (mx * ca - my * sa)
    by_mil = cy_mil + (mx * sa + my * ca)
    return bx_mil * MIL_TO_MM, by_mil * MIL_TO_MM


def _rotate_offset(dx: float, dy: float, angle_deg: float) -> tuple[float, float]:
    """Rotate a 2D offset vector (dx, dy) counter-clockwise by angle_deg degrees."""
    if abs(dx) < 1e-12 and abs(dy) < 1e-12:
        return 0.0, 0.0
    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    return dx * ca - dy * sa, dx * sa + dy * ca


def _sample_arc(sx: float, sy: float, ex: float, ey: float, sweep_deg: float, max_chord_err_mm: float = 0.005) -> list[tuple[float, float]]:
    if abs(sweep_deg) < 1e-3:
        return [(ex, ey)]
    if abs(abs(sweep_deg) - 360.0) < 1e-2 or (abs(ex - sx) < 1e-9 and abs(ey - sy) < 1e-9):
        return [(ex, ey)]
    dx = ex - sx
    dy = ey - sy
    chord = math.hypot(dx, dy)
    if chord < 1e-9:
        return [(ex, ey)]
    half = math.radians(sweep_deg) / 2.0
    sin_half = math.sin(half)
    if abs(sin_half) < 1e-6:
        return [(ex, ey)]
    r = abs(chord / (2.0 * sin_half))
    # 根据最大弦高误差自适应加密段数（限制在 8..64 段）
    steps = max(8, min(64, int(math.ceil(abs(math.radians(sweep_deg)) / (2.0 * math.acos(max(0.0, 1.0 - max_chord_err_mm / max(r, 0.1)))))))) if r > max_chord_err_mm else 12
    h = chord / (2.0 * math.tan(half))
    mx, my = (sx + ex) / 2.0, (sy + ey) / 2.0
    ux, uy = dx / chord, dy / chord
    cx = mx - h * uy
    cy = my + h * ux
    start_a = math.atan2(sy - cy, sx - cx)
    out: list[tuple[float, float]] = []
    for s in range(1, steps + 1):
        a = start_a + math.radians(sweep_deg) * (s / steps)
        out.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return out


def decode_v3_path(path_tokens: Any, scale_to_mm: float) -> list[list[tuple[float, float]]]:
    """
    解码嘉立创 V3 path 语法为封闭多边形列表 (单位 mm)。
    支持嵌套多环列表、矩形 ["R", x, y, w, h, rx?, angle?]、圆 ["CIRCLE", cx, cy, r] 以及 L/ARC。
    """
    if not isinstance(path_tokens, list) or not path_tokens:
        return []

    polygons: list[list[tuple[float, float]]] = []
    if isinstance(path_tokens[0], list):
        for sub in path_tokens:
            polygons.extend(decode_v3_path(sub, scale_to_mm))
        return polygons

    first = path_tokens[0]
    if first == "R" and len(path_tokens) >= 5:
        x = float(path_tokens[1]) * scale_to_mm
        y = float(path_tokens[2]) * scale_to_mm
        w = float(path_tokens[3]) * scale_to_mm
        h = float(path_tokens[4]) * scale_to_mm
        angle_deg = float(path_tokens[6]) if len(path_tokens) >= 7 and isinstance(path_tokens[6], (int, float)) else 0.0
        x1, x2 = sorted((x, x + w))
        ya, yb = sorted((y - h, y))
        pts = [(x1, ya), (x2, ya), (x2, yb), (x1, yb)]
        if abs(angle_deg) > 1e-6:
            cx, cy = (x1 + x2) / 2.0, (ya + yb) / 2.0
            rad = math.radians(angle_deg)
            ca, sa = math.cos(rad), math.sin(rad)
            pts = [(cx + (px - cx) * ca - (py - cy) * sa, cy + (px - cx) * sa + (py - cy) * ca) for px, py in pts]
        return [pts]

    if first == "CIRCLE" and len(path_tokens) >= 4:
        cx = float(path_tokens[1]) * scale_to_mm
        cy = float(path_tokens[2]) * scale_to_mm
        steps = 24
        r = (abs(float(path_tokens[3])) * scale_to_mm) / math.cos(math.pi / steps)
        pts = [
            (cx + r * math.cos(2.0 * math.pi * k / steps), cy + r * math.sin(2.0 * math.pi * k / steps))
            for k in range(steps)
        ]
        return [pts]

    if isinstance(first, (int, float)) and len(path_tokens) >= 2:
        pts: list[tuple[float, float]] = [(float(path_tokens[0]) * scale_to_mm, float(path_tokens[1]) * scale_to_mm)]
        idx = 2
        mode = "L"
        while idx < len(path_tokens):
            tok = path_tokens[idx]
            if isinstance(tok, str):
                mode = tok.upper()
                idx += 1
                if mode == "ARC" and idx + 2 < len(path_tokens):
                    sweep_deg = float(path_tokens[idx])
                    ex = float(path_tokens[idx + 1]) * scale_to_mm
                    ey = float(path_tokens[idx + 2]) * scale_to_mm
                    sx, sy = pts[-1]
                    pts.extend(_sample_arc(sx, sy, ex, ey, sweep_deg))
                    idx += 3
                elif mode == "C" and idx + 5 < len(path_tokens):
                    # 贝塞尔控制点：取终点作为保守直线段近似（消耗全部 6 个参数）
                    pts.append((float(path_tokens[idx + 4]) * scale_to_mm, float(path_tokens[idx + 5]) * scale_to_mm))
                    idx += 6
                continue
            if mode == "ARC" and idx + 2 < len(path_tokens):
                sweep_deg = float(path_tokens[idx])
                ex = float(path_tokens[idx + 1]) * scale_to_mm
                ey = float(path_tokens[idx + 2]) * scale_to_mm
                sx, sy = pts[-1]
                pts.extend(_sample_arc(sx, sy, ex, ey, sweep_deg))
                idx += 3
            elif idx + 1 < len(path_tokens) and isinstance(path_tokens[idx + 1], (int, float)):
                pts.append((float(path_tokens[idx]) * scale_to_mm, float(path_tokens[idx + 1]) * scale_to_mm))
                idx += 2
            else:
                idx += 1
        if len(pts) >= 2:
            polygons.append(pts)
    return polygons


def parse_v3_file(path: Path) -> list[V3DocScope]:
    """
    解析 V3 日志文件为 DOCHEAD 物理片段，遵守 split("\n") 安全断行与 json 解析容错。
    每个片段独立记录其 records、warnings、conflicts、parse_errors。
    """
    raw_bytes = path.read_bytes()
    text = raw_bytes.decode("utf-8-sig")
    lines = [ln.rstrip("\r") for ln in text.split("\n")]
    scopes: list[V3DocScope] = []
    cur_scope: V3DocScope | None = None
    file_parse_errors: list[str] = []

    for line_no, raw_line in enumerate(lines, 1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        if "||" not in stripped:
            file_parse_errors.append(f"{path.name}:{line_no} 缺少 V3 分隔符 '||'")
            continue
        left, right = stripped.split("||", 1)
        if right.endswith("|"):
            right = right[:-1]
        try:
            meta = json.loads(left)
        except json.JSONDecodeError as exc:
            file_parse_errors.append(f"{path.name}:{line_no} 元数据 JSON 解析失败: {exc}")
            continue

        rec_type = str(meta.get("type", ""))
        rec_id = canonical_id(meta.get("id", ""))
        ticket = int(meta.get("ticket", 0) or 0)

        deleted = False
        if right in ("", '""'):
            payload = None
            deleted = True
        else:
            try:
                payload = json.loads(right)
            except json.JSONDecodeError as exc:
                file_parse_errors.append(f"{path.name}:{line_no} 载荷 JSON 解析失败: {exc}")
                continue

        if rec_type == "DOCHEAD":
            hdr = payload if isinstance(payload, dict) else {}
            cur_scope = V3DocScope(
                doc_index=len(scopes),
                doc_type=str(hdr.get("docType", "UNKNOWN")),
                uuid=str(hdr.get("uuid", "")),
                title="",
                client=str(hdr.get("client", "")),
                start_line=line_no,
                end_line=line_no,
                header_payload=hdr,
                max_ticket=ticket,
            )
            if file_parse_errors:
                cur_scope.warnings.extend([f"PARSE_ERROR: {e}" for e in file_parse_errors])
                file_parse_errors.clear()
            scopes.append(cur_scope)
            continue

        if cur_scope is None:
            file_parse_errors.append(f"{path.name}:{line_no} 记录出现在首个 DOCHEAD 之前")
            continue

        cur_scope.end_line = line_no
        if ticket > cur_scope.max_ticket:
            cur_scope.max_ticket = ticket
        if rec_type not in KNOWN_V3_TYPES:
            cur_scope.unknown_types[rec_type] = cur_scope.unknown_types.get(rec_type, 0) + 1

        rec = V3Record(
            line_no=line_no,
            raw_line=raw_line,
            rec_type=rec_type,
            rec_id=rec_id,
            ticket=ticket,
            payload=payload,
            deleted=deleted,
            doc_index=cur_scope.doc_index,
        )
        cur_scope.records.append(rec)

    if file_parse_errors and scopes:
        scopes[0].warnings.extend([f"PARSE_ERROR: {e}" for e in file_parse_errors])

    # 在单片段上运行重放便于直接调用 parse_v3_file 的单测使用
    for scope in scopes:
        _replay_records_into_scope(scope, [(scope.client, scope.records)], path.name)

    return scopes


def _replay_records_into_scope(
    target_scope: V3DocScope,
    chunks: list[tuple[str, list[V3Record]]],
    file_name: str,
) -> None:
    """按 (ticket, client 字典序较大, line_no) 规则合并重放记录与 DELETE_DOC。"""
    winners: dict[tuple[str, str], tuple[int, str, int, V3Record]] = {}
    del_doc_winner: tuple[int, str, int, bool] | None = None

    for client_id, recs in chunks:
        for rec in recs:
            if rec.ticket > target_scope.max_ticket:
                target_scope.max_ticket = rec.ticket
            if rec.rec_type == "DELETE_DOC":
                # 空载荷 DELETE_DOC 表示删除标记本身被删除 -> 恢复 (isDelete=False)
                if rec.deleted or rec.payload is None:
                    is_del = False
                elif isinstance(rec.payload, dict):
                    is_del = bool(rec.payload.get("isDelete", True))
                else:
                    is_del = True
                rank = (rec.ticket, client_id, rec.line_no)
                if del_doc_winner is None or rank > del_doc_winner[:3]:
                    del_doc_winner = (rec.ticket, client_id, rec.line_no, is_del)
                continue

            key = (rec.rec_type, rec.rec_id)
            rank = (rec.ticket, client_id, rec.line_no)
            prev = winners.get(key)
            if prev is None:
                winners[key] = (rec.ticket, client_id, rec.line_no, rec)
            else:
                if (rec.ticket, client_id) > (prev[0], prev[1]):
                    winners[key] = (rec.ticket, client_id, rec.line_no, rec)
                elif rec.ticket == prev[0] and client_id == prev[1]:
                    target_scope.warnings.append(
                        f"{file_name}:{rec.line_no} 发现同票记录 {key} ticket={rec.ticket} (prev@{prev[2]})"
                    )
                    if prev[3].payload != rec.payload or prev[3].deleted != rec.deleted:
                        target_scope.conflicts.append(
                            f"{file_name}:{rec.line_no} 同票同client载荷冲突 {key} ticket={rec.ticket}"
                        )
                    if rec.line_no > prev[2]:
                        winners[key] = (rec.ticket, client_id, rec.line_no, rec)
                elif rec.ticket == prev[0]:
                    target_scope.warnings.append(
                        f"{file_name}:{rec.line_no} 发现同票不同client记录 {key} ticket={rec.ticket}"
                    )

    if del_doc_winner is not None:
        target_scope.deleted_doc = del_doc_winner[3]

    cleaned: dict[tuple[str, str], V3Record] = {}
    for k, (_, _, _, r) in winners.items():
        if not r.deleted and r.payload is not None:
            cleaned[k] = r
            if k[0] == "META" and isinstance(r.payload, dict):
                target_scope.title = str(r.payload.get("title", target_scope.title))
    target_scope.active_records = cleaned


def merge_logical_scopes(scopes: list[V3DocScope], file_name: str) -> list[V3DocScope]:
    """同一文件内若有相同 (docType, uuid) 的多个 DOCHEAD 分段，合并为一个逻辑文档再按 ticket 重放。"""
    grouped: dict[tuple[str, str], list[V3DocScope]] = {}
    order: list[tuple[str, str]] = []
    for idx, sc in enumerate(scopes):
        key = (sc.doc_type, sc.uuid or f"__no_uuid_{idx}")
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(sc)

    merged: list[V3DocScope] = []
    for key in order:
        group = grouped[key]
        if len(group) == 1:
            merged.append(group[0])
            continue
        last = group[-1]
        comb = V3DocScope(
            doc_index=last.doc_index,
            doc_type=last.doc_type,
            uuid=last.uuid,
            title=last.title,
            client=last.client,
            start_line=group[0].start_line,
            end_line=last.end_line,
            header_payload=last.header_payload,
            max_ticket=max(g.max_ticket for g in group),
        )
        for g in group:
            comb.records.extend(g.records)
            comb.warnings.extend(g.warnings)
            for uk, uc in g.unknown_types.items():
                comb.unknown_types[uk] = comb.unknown_types.get(uk, 0) + uc
        _replay_records_into_scope(comb, [(g.client, g.records) for g in group], file_name)
        merged.append(comb)
    return merged


def _hash_project_tree(project_dir: Path) -> str:
    h = hashlib.sha256()
    files = sorted(
        [
            p
            for p in project_dir.rglob("*")
            if p.is_file() and p.suffix.lower() in (".eprj3", ".esch2", ".epcb2", ".epan2", ".ecfg", ".evar")
        ],
        key=lambda x: x.relative_to(project_dir).as_posix(),
    )
    for fp in files:
        rel = fp.relative_to(project_dir).as_posix().encode("utf-8")
        h.update(rel)
        h.update(b"\0")
        h.update(fp.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def _parse_bool_attr(val: str | None) -> bool | None:
    if val is None:
        return None
    s = str(val).strip().lower()
    if s in ("1", "true", "yes", "y", "是", "dnp"):
        return True
    if s in ("0", "false", "no", "n", "否"):
        return False
    return None


def _extract_attr_map(scope: V3DocScope) -> dict[str, dict[str, tuple[str, Any, V3Record]]]:
    out: dict[str, dict[str, tuple[str, Any, V3Record]]] = {}
    for (rtype, _), rec in scope.active_records.items():
        if rtype != "ATTR" or not isinstance(rec.payload, dict):
            continue
        pid = rec.payload.get("parentId")
        key = rec.payload.get("key")
        if pid and key:
            val = rec.payload.get("value")
            val_str = "" if val is None else str(val)
            out.setdefault(str(pid), {})[str(key)] = (val_str, rec.payload, rec)
    return out


def _resolve_device_and_attrs(
    comp_attr: dict[str, tuple[str, Any, V3Record]],
    inline: dict[str, Any],
    device_attrs_by_uuid: dict[str, dict[str, str]],
) -> tuple[str, str, str, str, str, str, bool, bool]:
    """
    对称解析原理图与 PCB 端器件元属性（优先级: ATTR > inline attrs > DEVICE.META.attributes）。
    显式 ATTR/inline 的 False 能覆盖 DEVICE 默认 True。
    """
    dev_uuid = comp_attr.get("Device", ("", None, None))[0]
    dev_name = ""
    if "DeviceName" in inline and inline["DeviceName"]:
        try:
            dn = json.loads(inline["DeviceName"])
            dev_name = str(dn.get("name", ""))
            if not dev_uuid:
                dev_uuid = str(dn.get("uuid", ""))
        except Exception:
            dev_name = str(inline["DeviceName"])

    dev_def = device_attrs_by_uuid.get(dev_uuid, {})

    def _pick(key: str) -> str:
        if key in comp_attr and comp_attr[key][0] != "":
            return comp_attr[key][0]
        if inline.get(key) not in (None, ""):
            return str(inline[key])
        return dev_def.get(key, "")

    sup_part = _pick("Supplier Part")
    mfg_part = _pick("Manufacturer Part")
    sup_name = _pick("Supplier")
    val = _pick("Value") or _pick("Name")

    # DNP / Exclude from BOM 按存在性优先级合并
    dnp_val = None
    for src_val in (
        comp_attr.get("DNP", (None, None, None))[0],
        inline.get("DNP"),
        dev_def.get("DNP"),
    ):
        b = _parse_bool_attr(None if src_val is None else str(src_val))
        if b is not None:
            dnp_val = b
            break

    ex_bom = False
    for k, invert in (("Exclude from BOM", False), ("Add into BOM", True)):
        found = None
        for src_val in (
            comp_attr.get(k, (None, None, None))[0],
            inline.get(k),
            dev_def.get(k),
        ):
            b = _parse_bool_attr(None if src_val is None else str(src_val))
            if b is not None:
                found = (not b) if invert else b
                break
        if found is not None:
            ex_bom = found
            break

    return dev_uuid, dev_name, sup_part, mfg_part, sup_name, val, bool(dnp_val), bool(ex_bom)


def _compute_pad_size_mm(pad_payload: dict[str, Any]) -> tuple[float, float, str]:
    dp = pad_payload.get("defaultPad") or {}
    w = float(dp.get("width", 0.0) or 0.0) * MIL_TO_MM
    h = float(dp.get("height", 0.0) or 0.0) * MIL_TO_MM
    pt = str(dp.get("padType", "RECT"))
    return w, h, pt


def parse_eprj3_project(project_dir: str | Path) -> ProjectSnapshot:
    """解析整个 .eprj3 文件夹工程为标准 ProjectSnapshot。"""
    root = Path(project_dir).resolve()
    eprj3_files = sorted(root.glob("*.eprj3"))
    if not eprj3_files:
        raise FileNotFoundError(f"在目录 {root} 下未找到 .eprj3 工程文件")
    eprj3_file = eprj3_files[0]
    eprj3_meta = json.loads(eprj3_file.read_text(encoding="utf-8-sig"))
    project_name = str(eprj3_meta.get("name") or root.name)

    pcb_files = sorted((root / "pcb").glob("*.epcb2")) if (root / "pcb").is_dir() else sorted(root.rglob("*.epcb2"))
    sch_files = sorted((root / "sch").rglob("*.esch2")) if (root / "sch").is_dir() else sorted(root.rglob("*.esch2"))

    snap = ProjectSnapshot(
        project_name=project_name,
        project_dir=root.as_posix(),
        eprj3_file=eprj3_file.as_posix(),
        pcb_file=pcb_files[0].as_posix() if pcb_files else None,
        sch_files=[f.as_posix() for f in sch_files],
        project_tree_sha256=_hash_project_tree(root),
    )

    # 缓存全部解析文件避免重复读磁盘
    parsed_cache: dict[Path, list[V3DocScope]] = {}
    for df in [*sch_files, *pcb_files]:
        raw_scopes = parse_v3_file(df)
        parsed_cache[df] = merge_logical_scopes(raw_scopes, df.name)

    # 0. 采集 DEVICE 默认属性
    device_attrs_by_uuid: dict[str, dict[str, str]] = {}
    for df, scopes in parsed_cache.items():
        for dsc in scopes:
            if dsc.deleted_doc or dsc.doc_type != "DEVICE" or not dsc.uuid:
                continue
            meta_rec = dsc.active_records.get(("META", "META"))
            if meta_rec and isinstance(meta_rec.payload, dict):
                attrs = meta_rec.payload.get("attributes") or {}
                if isinstance(attrs, dict):
                    device_attrs_by_uuid[dsc.uuid] = {
                        str(k): ("" if v is None else str(v)) for k, v in attrs.items()
                    }

    # 1. 解析原理图文件
    for sf in sch_files:
        for sc in parsed_cache[sf]:
            if sc.deleted_doc:
                continue
            for uk, uc in sc.unknown_types.items():
                snap.unknown_record_counts[uk] = snap.unknown_record_counts.get(uk, 0) + uc
            for w in sc.warnings:
                if w.startswith("PARSE_ERROR: "):
                    snap.parse_errors.append(w)
                else:
                    snap.replay_warnings.append(w)
            snap.replay_conflicts.extend(sc.conflicts)
            if sc.doc_type != "SCH_PAGE":
                continue
            attr_map = _extract_attr_map(sc)
            for (rtype, comp_id), rec in sc.active_records.items():
                if rtype != "COMPONENT" or not isinstance(rec.payload, dict):
                    continue
                comp_attrs = attr_map.get(comp_id, {})
                raw_inline = rec.payload.get("attrs") or {}
                designator = comp_attrs.get("Designator", ("", None, None))[0]
                if not designator or designator.startswith(("GND", "VCC", "PWR", "#")):
                    continue
                dev_uuid, dev_name, sup_part, mfg_part, _, val, dnp, ex_bom = _resolve_device_and_attrs(
                    comp_attrs, raw_inline, device_attrs_by_uuid
                )
                attr_ids = {k: v[2].rec_id for k, v in comp_attrs.items() if v[2] is not None}
                snap.sch_components.append(
                    SchematicComponentSummary(
                        comp_id=comp_id,
                        designator=designator,
                        device_uuid=dev_uuid,
                        device_name=dev_name,
                        supplier_part=sup_part,
                        manufacturer_part=mfg_part,
                        value=val,
                        dnp=dnp,
                        exclude_from_bom=ex_bom,
                        source_file=sf.as_posix(),
                        attr_ids=attr_ids,
                    )
                )

    if not pcb_files:
        return snap

    # 2. 解析主 PCB 文件
    pcb_path = pcb_files[0]
    pcb_scopes = parsed_cache[pcb_path]
    fp_by_uuid: dict[str, V3DocScope] = {}
    pcb_scope: V3DocScope | None = None

    for sc in pcb_scopes:
        if sc.deleted_doc:
            continue
        if sc.max_ticket > snap.max_ticket_pcb:
            snap.max_ticket_pcb = sc.max_ticket
        for uk, uc in sc.unknown_types.items():
            snap.unknown_record_counts[uk] = snap.unknown_record_counts.get(uk, 0) + uc
        for w in sc.warnings:
            if w.startswith("PARSE_ERROR: "):
                snap.parse_errors.append(w)
            else:
                snap.replay_warnings.append(w)
        snap.replay_conflicts.extend(sc.conflicts)
        if sc.doc_type == "FOOTPRINT" and sc.uuid:
            fp_by_uuid[sc.uuid] = sc
        elif sc.doc_type == "PCB" and pcb_scope is None:
            pcb_scope = sc

    if pcb_scope is None:
        return snap

    snap.format_version = str(pcb_scope.header_payload.get("editVersion", ""))

    # 2.1 解析图层
    for (rtype, rid), rec in pcb_scope.active_records.items():
        if rtype == "LAYER" and isinstance(rec.payload, dict):
            try:
                lid = int(json.loads(rid)[1]) if rid.startswith("[") else int(rec.payload.get("layerId", 0))
            except Exception:
                continue
            ltype = str(rec.payload.get("layerType", ""))
            snap.layers[lid] = LayerInfo(
                layer_id=lid,
                layer_type=ltype,
                layer_name=str(rec.payload.get("layerName", "")),
                use=bool(rec.payload.get("use", True)),
                is_plane=(ltype == "PLANE"),
            )

    # 2.2 解析 PAD_NET 四元组与 ATTR
    pad_nets: dict[tuple[str, str], str] = {}
    pad_nets_by_fp_pad: dict[tuple[str, str, str], str] = {}
    for (rtype, rid), rec in pcb_scope.active_records.items():
        if rtype == "PAD_NET" and isinstance(rec.payload, dict) and rid.startswith("["):
            try:
                arr = json.loads(rid)
                if len(arr) >= 4:
                    _, cid, pnum, fpid = arr[0], str(arr[1]), str(arr[2]), str(arr[3])
                    net = str(rec.payload.get("padNet") or "")
                    pad_nets[(cid, pnum)] = net
                    pad_nets_by_fp_pad[(cid, pnum, fpid)] = net
            except Exception:
                continue

    pcb_attrs = _extract_attr_map(pcb_scope)

    # 2.3 解析板框 (OUTLINE layerId=11: 支持 POLY 或 LINE)
    outline_pts: list[tuple[float, float]] = []
    for (rtype, _), rec in pcb_scope.active_records.items():
        if not isinstance(rec.payload, dict):
            continue
        if rtype == "POLY" and rec.payload.get("layerId") == 11:
            polys = decode_v3_path(rec.payload.get("path"), MIL_TO_MM)
            if polys and len(polys[0]) >= 3:
                outline_pts = polys[0]
                break
    snap.board_outline_mm = outline_pts
    if outline_pts:
        xs = [p[0] for p in outline_pts]
        ys = [p[1] for p in outline_pts]
        snap.board_bbox_mm = (min(xs), min(ys), max(xs), max(ys))

    # 2.4 解析 COMPONENT 及嵌入式 FOOTPRINT 变换
    for (rtype, comp_id), rec in pcb_scope.active_records.items():
        if rtype != "COMPONENT" or not isinstance(rec.payload, dict):
            continue
        d = rec.payload
        comp_attr = pcb_attrs.get(comp_id, {})
        inline = d.get("attrs") or {}
        designator = comp_attr.get("Designator", ("", None, None))[0] or str(inline.get("Designator", ""))
        fp_uuid = comp_attr.get("Footprint", ("", None, None))[0] or str(inline.get("Footprint", ""))
        cx_mil = float(d.get("x", 0.0) or 0.0)
        cy_mil = float(d.get("y", 0.0) or 0.0)
        angle_deg = float(d.get("angle", 0.0) or 0.0)
        layer_id = int(d.get("layerId", 1) or 1)
        is_bottom = layer_id == 2
        side = "BOTTOM" if is_bottom else "TOP"

        dev_uuid, dev_name, sup_part, mfg_part, sup_name, val, dnp, ex_bom = _resolve_device_and_attrs(
            comp_attr, inline, device_attrs_by_uuid
        )

        des_rec = comp_attr.get("Designator")
        des_attr_id = des_rec[2].rec_id if des_rec and des_rec[2] else ""

        fp_name = ""
        pads: list[PadInfo] = []
        if not fp_uuid or fp_uuid not in fp_by_uuid:
            snap.unresolved_footprints.append(f"{designator or comp_id}({fp_uuid or 'EMPTY'})")
        else:
            fp_sc = fp_by_uuid[fp_uuid]
            fp_name = fp_sc.title
            for (frtype, fid), frec in fp_sc.active_records.items():
                if not isinstance(frec.payload, dict):
                    continue
                fd = frec.payload
                if frtype == "PAD":
                    lx = float(fd.get("centerX", 0.0) or 0.0)
                    ly = float(fd.get("centerY", 0.0) or 0.0)
                    bx, by = transform_pcb_point(lx, ly, cx_mil, cy_mil, angle_deg, is_bottom)
                    pw, ph, ptype = _compute_pad_size_mm(fd)
                    plid = int(fd.get("layerId", 1) or 1)
                    eff_layer = mirror_layer_for_bottom(plid) if (is_bottom and plid != 12) else plid
                    pnum = str(fd.get("num", ""))
                    raw_pad_angle = float(fd.get("padAngle", 0.0) or 0.0)
                    pad_angle = ((-raw_pad_angle if is_bottom else raw_pad_angle) + angle_deg) % 360.0
                    net = (
                        pad_nets_by_fp_pad[(comp_id, pnum, fid)]
                        if (comp_id, pnum, fid) in pad_nets_by_fp_pad
                        else pad_nets.get((comp_id, pnum), "")
                    )

                    hole_obj = fd.get("hole")
                    plated = bool(fd.get("plated", True))
                    hw_mm = float(hole_obj.get("width", 0.0) or 0.0) * MIL_TO_MM if isinstance(hole_obj, dict) else None
                    hh_mm = float(hole_obj.get("height", 0.0) or 0.0) * MIL_TO_MM if isinstance(hole_obj, dict) else None
                    htype = str(hole_obj.get("holeType", "ROUND")) if isinstance(hole_obj, dict) else None
                    hx: float | None = None
                    hy: float | None = None
                    rel_ang = float(fd.get("relativeAngle", 0.0) or 0.0)
                    hole_ang: float | None = (pad_angle + (-rel_ang if is_bottom else rel_ang)) % 360.0 if isinstance(hole_obj, dict) else None
                    if isinstance(hole_obj, dict):
                        h_off_x = float(fd.get("padOffsetX", 0.0) or 0.0)
                        h_off_y = float(fd.get("padOffsetY", 0.0) or 0.0)
                        rox, roy = _rotate_offset(h_off_x, h_off_y, raw_pad_angle)
                        hx, hy = transform_pcb_point(
                            lx + rox, ly + roy, cx_mil, cy_mil, angle_deg, is_bottom
                        )

                    top_exp = fd.get("topSolderExpansion")
                    bot_exp = fd.get("bottomSolderExpansion")
                    top_exp_mm = float(top_exp) * MIL_TO_MM if top_exp is not None else None
                    bot_exp_mm = float(bot_exp) * MIL_TO_MM if bot_exp is not None else None
                    if is_bottom:
                        top_exp_mm, bot_exp_mm = bot_exp_mm, top_exp_mm

                    pad_obj = PadInfo(
                        pad_id=fid,
                        num=pnum,
                        comp_id=comp_id,
                        designator=designator,
                        layer_id=eff_layer,
                        x_mm=bx,
                        y_mm=by,
                        width_mm=pw,
                        height_mm=ph,
                        angle_deg=pad_angle,
                        pad_type=ptype,
                        net=net,
                        plated=plated,
                        hole_width_mm=hw_mm,
                        hole_height_mm=hh_mm,
                        hole_type=htype,
                        hole_x_mm=hx,
                        hole_y_mm=hy,
                        hole_angle_deg=hole_ang,
                        top_solder_exp_mm=top_exp_mm,
                        bottom_solder_exp_mm=bot_exp_mm,
                        source_file=pcb_path.as_posix(),
                        source_doc_uuid=fp_uuid,
                        source_ticket=frec.ticket,
                    )
                    pads.append(pad_obj)
                    if net:
                        snap.nets.setdefault(net, []).append(f"{designator}.{pnum}")
                    if isinstance(hole_obj, dict) and not plated:
                        if hx is None or hy is None:
                            hx, hy = bx, by
                        snap.holes.append(
                            HoleInfo(
                                hole_id=f"{comp_id}:{fid}",
                                kind="NPTH_SLOT" if htype == "SLOT" else "NPTH_PAD",
                                x_mm=hx,
                                y_mm=hy,
                                width_mm=hw_mm or 0.0,
                                height_mm=hh_mm or 0.0,
                                hole_type=htype or "ROUND",
                                angle_deg=hole_ang if hole_ang is not None else pad_angle,
                                comp_id=comp_id,
                                designator=designator,
                                own_copper_d_mm=max(pw, ph),
                                source_file=pcb_path.as_posix(),
                                source_doc_uuid=fp_uuid,
                                source_ticket=frec.ticket,
                            )
                        )
                elif frtype == "FILL" and fd.get("layerId") == 12:
                    raw_path = fd.get("path")
                    c_items = raw_path if (isinstance(raw_path, list) and raw_path and isinstance(raw_path[0], list)) else ([raw_path] if isinstance(raw_path, list) else [])
                    for c_idx, item in enumerate(c_items):
                        if isinstance(item, list) and len(item) >= 4 and str(item[0]).upper() == "CIRCLE":
                            try:
                                lx, ly, rad = float(item[1]), float(item[2]), float(item[3])
                            except (TypeError, ValueError):
                                continue
                            if rad > 0:
                                bx, by = transform_pcb_point(lx, ly, cx_mil, cy_mil, angle_deg, is_bottom)
                                d_mm = 2.0 * rad * MIL_TO_MM
                                snap.holes.append(
                                    HoleInfo(
                                        hole_id=f"{comp_id}:{fid}:{c_idx}",
                                        kind="NPTH_LOCATOR",
                                        x_mm=bx,
                                        y_mm=by,
                                        width_mm=d_mm,
                                        height_mm=d_mm,
                                        hole_type="ROUND",
                                        angle_deg=0.0,
                                        comp_id=comp_id,
                                        designator=designator,
                                        own_copper_d_mm=0.0,
                                        source_file=pcb_path.as_posix(),
                                        source_doc_uuid=fp_uuid,
                                        source_ticket=frec.ticket,
                                    )
                                )
                elif frtype in ("LINE", "POLY") and fd.get("layerId") in (3, 4):
                    flid = int(fd.get("layerId"))
                    eff_layer = mirror_layer_for_bottom(flid) if is_bottom else flid
                    if frtype == "LINE":
                        x1, y1 = transform_pcb_point(float(fd["startX"]), float(fd["startY"]), cx_mil, cy_mil, angle_deg, is_bottom)
                        x2, y2 = transform_pcb_point(float(fd["endX"]), float(fd["endY"]), cx_mil, cy_mil, angle_deg, is_bottom)
                        snap.silk_items.append(
                            SilkItem(
                                item_id=f"{comp_id}:{fid}",
                                origin="footprint_silk",
                                layer_id=eff_layer,
                                kind="segment",
                                x_mm=x1,
                                y_mm=y1,
                                x2_mm=x2,
                                y2_mm=y2,
                                width_mm=float(fd.get("width", 6.0) or 6.0) * MIL_TO_MM,
                                comp_id=comp_id,
                                designator=designator,
                                editable_board_level=False,
                                source_file=pcb_path.as_posix(),
                                source_doc_uuid=fp_uuid,
                                source_ticket=frec.ticket,
                            )
                        )
                    else:
                        local_polys = decode_v3_path(fd.get("path"), 1.0)
                        for lp in local_polys:
                            bpts = [transform_pcb_point(px, py, cx_mil, cy_mil, angle_deg, is_bottom) for px, py in lp]
                            snap.silk_items.append(
                                SilkItem(
                                    item_id=f"{comp_id}:{fid}",
                                    origin="footprint_silk",
                                    layer_id=eff_layer,
                                    kind="polyline",
                                    points_mm=bpts,
                                    width_mm=float(fd.get("width", 6.0) or 6.0) * MIL_TO_MM,
                                    comp_id=comp_id,
                                    designator=designator,
                                    editable_board_level=False,
                                    source_file=pcb_path.as_posix(),
                                    source_doc_uuid=fp_uuid,
                                    source_ticket=frec.ticket,
                                )
                            )
                elif frtype == "STRING" and fd.get("layerId") in (3, 4):
                    flid = int(fd.get("layerId"))
                    eff_layer = mirror_layer_for_bottom(flid) if is_bottom else flid
                    bx, by = transform_pcb_point(float(fd.get("x", 0.0)), float(fd.get("y", 0.0)), cx_mil, cy_mil, angle_deg, is_bottom)
                    raw_ang = float(fd.get("angle", 0.0) or 0.0)
                    snap.silk_items.append(
                        SilkItem(
                            item_id=f"{comp_id}:{fid}",
                            origin="footprint_text",
                            layer_id=eff_layer,
                            kind="text_box",
                            text=str(fd.get("text", "")),
                            x_mm=bx,
                            y_mm=by,
                            height_mm=float(fd.get("fontSize", 40.0) or 40.0) * MIL_TO_MM,
                            width_mm=float(fd.get("strokeWidth", 6.0) or 6.0) * MIL_TO_MM,
                            angle_deg=((-raw_ang if is_bottom else raw_ang) + angle_deg) % 360.0,
                            text_origin=str(fd.get("origin", "CENTER_MIDDLE") or "CENTER_MIDDLE"),
                            comp_id=comp_id,
                            designator=designator,
                            editable_board_level=False,
                            source_file=pcb_path.as_posix(),
                            source_doc_uuid=fp_uuid,
                            source_ticket=frec.ticket,
                        )
                    )

        # 可见位号 ATTR (key == "Designator", valueVisible == true, layerId == 3/4)
        if des_rec and isinstance(des_rec[1], dict):
            ad = des_rec[1]
            arec = des_rec[2]
            alid = int(ad.get("layerId", 0) or 0)
            if bool(ad.get("valueVisible", False)) and alid in (3, 4) and ad.get("x") is not None and ad.get("y") is not None:
                snap.silk_items.append(
                    SilkItem(
                        item_id=arec.rec_id,
                        origin="board_attr_designator",
                        layer_id=alid,
                        kind="text_box",
                        text=designator,
                        x_mm=float(ad["x"]) * MIL_TO_MM,
                        y_mm=float(ad["y"]) * MIL_TO_MM,
                        height_mm=float(ad.get("fontSize", 45.0) or 45.0) * MIL_TO_MM,
                        width_mm=float(ad.get("strokeWidth", 6.0) or 6.0) * MIL_TO_MM,
                        angle_deg=float(ad.get("angle", 0.0) or 0.0),
                        text_origin=str(ad.get("origin", "LEFT_BOTTOM") or "LEFT_BOTTOM"),
                        comp_id=comp_id,
                        designator=designator,
                        editable_board_level=True,
                        attr_key="Designator",
                        source_file=pcb_path.as_posix(),
                        source_doc_uuid=pcb_scope.uuid,
                        source_ticket=arec.ticket,
                    )
                )

        raw_attrs_str = {k: v[0] for k, v in comp_attr.items()}
        snap.components.append(
            ComponentInfo(
                comp_id=comp_id,
                designator=designator,
                layer_id=layer_id,
                side=side,
                x_mm=cx_mil * MIL_TO_MM,
                y_mm=cy_mil * MIL_TO_MM,
                angle_deg=angle_deg,
                footprint_uuid=fp_uuid,
                footprint_name=fp_name,
                device_uuid=dev_uuid,
                device_name=dev_name,
                supplier_part=sup_part,
                manufacturer_part=mfg_part,
                supplier=sup_name,
                value=val,
                dnp=dnp,
                exclude_from_bom=ex_bom,
                pads=pads,
                raw_attrs=raw_attrs_str,
                designator_attr_id=des_attr_id,
                source_file=pcb_path.as_posix(),
                source_doc_uuid=pcb_scope.uuid,
                source_ticket=rec.ticket,
            )
        )

    # 2.5 解析板级孤立 PAD / VIA / LINE / REGION / POUR+POURED / STRING，以及记录跳过复杂图元计数
    pours_map: dict[str, tuple[V3Record, dict[str, Any]]] = {}
    poured_map: dict[str, tuple[V3Record, dict[str, Any]]] = {}

    for (rtype, rid), rec in pcb_scope.active_records.items():
        if not isinstance(rec.payload, dict):
            continue
        d = rec.payload
        if rtype == "PAD":
            hole_obj = d.get("hole")
            plated = bool(d.get("plated", True))
            pw, ph, ptype = _compute_pad_size_mm(d)
            pad_cx_mil = float(d.get("centerX", 0.0) or 0.0)
            pad_cy_mil = float(d.get("centerY", 0.0) or 0.0)
            bx = pad_cx_mil * MIL_TO_MM
            by = pad_cy_mil * MIL_TO_MM
            pad_angle = float(d.get("padAngle", 0.0) or 0.0) % 360.0
            rel_ang = float(d.get("relativeAngle", 0.0) or 0.0)
            hole_ang = (pad_angle + rel_ang) % 360.0
            hx = bx
            hy = by
            hw: float | None = None
            hh: float | None = None
            ht: str | None = None
            if isinstance(hole_obj, dict):
                hw = float(hole_obj.get("width", 0.0) or 0.0) * MIL_TO_MM
                hh = float(hole_obj.get("height", 0.0) or 0.0) * MIL_TO_MM
                ht = str(hole_obj.get("holeType", "ROUND"))
                h_off_x = float(d.get("padOffsetX", 0.0) or 0.0)
                h_off_y = float(d.get("padOffsetY", 0.0) or 0.0)
                rox, roy = _rotate_offset(h_off_x, h_off_y, pad_angle)
                hx = (pad_cx_mil + rox) * MIL_TO_MM
                hy = (pad_cy_mil + roy) * MIL_TO_MM
            if isinstance(hole_obj, dict) and not plated:
                snap.holes.append(
                    HoleInfo(
                        hole_id=rid,
                        kind="NPTH_SLOT" if ht == "SLOT" else "NPTH_PAD",
                        x_mm=hx,
                        y_mm=hy,
                        width_mm=hw or 0.0,
                        height_mm=hh or 0.0,
                        hole_type=ht or "ROUND",
                        angle_deg=hole_ang,
                        own_copper_d_mm=max(pw, ph) if max(pw, ph) > 0.05 else 0.0,
                        source_file=pcb_path.as_posix(),
                        source_doc_uuid=pcb_scope.uuid,
                        source_ticket=rec.ticket,
                    )
                )
            else:
                top_exp = d.get("topSolderExpansion")
                bot_exp = d.get("bottomSolderExpansion")
                snap.board_pads.append(
                    PadInfo(
                        pad_id=rid,
                        num=str(d.get("num", "")),
                        comp_id="",
                        designator="BOARD",
                        layer_id=int(d.get("layerId", 12) or 12),
                        x_mm=bx,
                        y_mm=by,
                        width_mm=pw,
                        height_mm=ph,
                        angle_deg=pad_angle,
                        pad_type=ptype,
                        net=str(d.get("netName") or ""),
                        plated=plated,
                        hole_width_mm=hw,
                        hole_height_mm=hh,
                        hole_type=ht,
                        hole_x_mm=hx if isinstance(hole_obj, dict) else None,
                        hole_y_mm=hy if isinstance(hole_obj, dict) else None,
                        hole_angle_deg=hole_ang if isinstance(hole_obj, dict) else None,
                        top_solder_exp_mm=float(top_exp) * MIL_TO_MM if top_exp is not None else None,
                        bottom_solder_exp_mm=float(bot_exp) * MIL_TO_MM if bot_exp is not None else None,
                        source_file=pcb_path.as_posix(),
                        source_doc_uuid=pcb_scope.uuid,
                        source_ticket=rec.ticket,
                    )
                )
        elif rtype == "VIA":
            top_exp = d.get("topSolderExpansion")
            bot_exp = d.get("bottomSolderExpansion")
            top_exp_mm = float(top_exp) * MIL_TO_MM if top_exp is not None else None
            bot_exp_mm = float(bot_exp) * MIL_TO_MM if bot_exp is not None else None
            hole_mm = float(d.get("holeDiameter", 0.0) or 0.0) * MIL_TO_MM
            diam_mm = float(d.get("viaDiameter", 0.0) or 0.0) * MIL_TO_MM
            # 只有显式设置且负扩展足以掩盖孔口/铜环时，才能直接确认为全盖油
            tented_top = top_exp_mm is None or (top_exp_mm <= -diam_mm / 2.0)
            tented_bot = bot_exp_mm is None or (bot_exp_mm <= -diam_mm / 2.0)
            snap.vias.append(
                ViaInfo(
                    via_id=rid,
                    x_mm=float(d.get("centerX", 0.0) or 0.0) * MIL_TO_MM,
                    y_mm=float(d.get("centerY", 0.0) or 0.0) * MIL_TO_MM,
                    hole_mm=hole_mm,
                    diameter_mm=diam_mm,
                    net=str(d.get("netName") or ""),
                    via_type=str(d.get("viaType", "NORMAL")),
                    top_solder_exp_mm=top_exp_mm,
                    bottom_solder_exp_mm=bot_exp_mm,
                    tented_top=tented_top,
                    tented_bottom=tented_bot,
                    rule_name=str(d.get("ruleName") or ""),
                    source_file=pcb_path.as_posix(),
                    source_doc_uuid=pcb_scope.uuid,
                    source_ticket=rec.ticket,
                )
            )
        elif rtype == "LINE":
            lid = int(d.get("layerId", 1) or 1)
            linfo = snap.layers.get(lid)
            if linfo and linfo.layer_type in ("TOP", "BOTTOM", "SIGNAL", "PLANE"):
                snap.tracks.append(
                    TrackInfo(
                        track_id=rid,
                        layer_id=lid,
                        x1_mm=float(d.get("startX", 0.0) or 0.0) * MIL_TO_MM,
                        y1_mm=float(d.get("startY", 0.0) or 0.0) * MIL_TO_MM,
                        x2_mm=float(d.get("endX", 0.0) or 0.0) * MIL_TO_MM,
                        y2_mm=float(d.get("endY", 0.0) or 0.0) * MIL_TO_MM,
                        width_mm=float(d.get("width", 6.0) or 6.0) * MIL_TO_MM,
                        net=str(d.get("netName") or ""),
                        source_file=pcb_path.as_posix(),
                        source_doc_uuid=pcb_scope.uuid,
                        source_ticket=rec.ticket,
                    )
                )
            elif lid in (3, 4):
                snap.silk_items.append(
                    SilkItem(
                        item_id=rid,
                        origin="board_line",
                        layer_id=lid,
                        kind="segment",
                        x_mm=float(d.get("startX", 0.0) or 0.0) * MIL_TO_MM,
                        y_mm=float(d.get("startY", 0.0) or 0.0) * MIL_TO_MM,
                        x2_mm=float(d.get("endX", 0.0) or 0.0) * MIL_TO_MM,
                        y2_mm=float(d.get("endY", 0.0) or 0.0) * MIL_TO_MM,
                        width_mm=float(d.get("width", 6.0) or 6.0) * MIL_TO_MM,
                        editable_board_level=True,
                        source_file=pcb_path.as_posix(),
                        source_doc_uuid=pcb_scope.uuid,
                        source_ticket=rec.ticket,
                    )
                )
        elif rtype in ("ARC", "FILL") and int(d.get("layerId", 0) or 0) in (1, 2, 12, 15, 16):
            handled_fill = False
            if rtype == "FILL" and int(d.get("layerId", 0) or 0) == 12:
                raw_path = d.get("path")
                c_items = (
                    raw_path
                    if (isinstance(raw_path, list) and raw_path and isinstance(raw_path[0], list))
                    else ([raw_path] if isinstance(raw_path, list) else [])
                )
                for c_idx, item in enumerate(c_items):
                    if isinstance(item, list) and len(item) >= 4 and str(item[0]).upper() == "CIRCLE":
                        try:
                            lx, ly, rad = float(item[1]), float(item[2]), float(item[3])
                        except (TypeError, ValueError):
                            continue
                        if rad > 0:
                            snap.holes.append(
                                HoleInfo(
                                    hole_id=f"board:{rid}:{c_idx}",
                                    kind="NPTH_LOCATOR",
                                    x_mm=lx * MIL_TO_MM,
                                    y_mm=ly * MIL_TO_MM,
                                    width_mm=2.0 * rad * MIL_TO_MM,
                                    height_mm=2.0 * rad * MIL_TO_MM,
                                    hole_type="ROUND",
                                    angle_deg=0.0,
                                    own_copper_d_mm=0.0,
                                    source_file=pcb_path.as_posix(),
                                    source_doc_uuid=pcb_scope.uuid,
                                    source_ticket=rec.ticket,
                                )
                            )
                            handled_fill = True
            if not handled_fill:
                snap.skipped_record_counts[f"COPPER_{rtype}"] = snap.skipped_record_counts.get(f"COPPER_{rtype}", 0) + 1
        elif rtype == "STRING" and int(d.get("layerId", 0) or 0) in (3, 4):
            snap.silk_items.append(
                SilkItem(
                    item_id=rid,
                    origin="board_string",
                    layer_id=int(d["layerId"]),
                    kind="text_box",
                    text=str(d.get("text", "")),
                    x_mm=float(d.get("x", 0.0) or 0.0) * MIL_TO_MM,
                    y_mm=float(d.get("y", 0.0) or 0.0) * MIL_TO_MM,
                    height_mm=float(d.get("fontSize", 40.0) or 40.0) * MIL_TO_MM,
                    width_mm=float(d.get("strokeWidth", 6.0) or 6.0) * MIL_TO_MM,
                    angle_deg=float(d.get("angle", 0.0) or 0.0),
                    text_origin=str(d.get("origin", "CENTER_MIDDLE") or "CENTER_MIDDLE"),
                    editable_board_level=True,
                    source_file=pcb_path.as_posix(),
                    source_doc_uuid=pcb_scope.uuid,
                    source_ticket=rec.ticket,
                )
            )
        elif rtype == "REGION":
            reg_type = str(d.get("regionType", ""))
            prohibit = [str(p) for p in (d.get("prohibitType") or [])]
            polys = decode_v3_path(d.get("path"), MIL_TO_MM)
            is_rf = reg_type == "PROHIBIT" and any(pt in prohibit for pt in ("COPPER", "TRACK", "PLANE", "FILL", "POUR"))
            snap.regions.append(
                RegionInfo(
                    region_id=rid,
                    layer_id=int(d.get("layerId", 12) or 12),
                    region_type=reg_type,
                    name=str(d.get("name", "")),
                    prohibit_types=prohibit,
                    polygon_mm=polys[0] if polys else [],
                    is_rf_keepout=is_rf,
                    source_file=pcb_path.as_posix(),
                    source_doc_uuid=pcb_scope.uuid,
                    source_ticket=rec.ticket,
                )
            )
        elif rtype == "POUR":
            pours_map[rid] = (rec, d)
        elif rtype == "POURED" and rid.startswith("["):
            try:
                arr = json.loads(rid)
                if len(arr) >= 2:
                    pours_pid = str(arr[1])
                    prev_p = poured_map.get(pours_pid)
                    if prev_p is None or rec.ticket >= prev_p[0].ticket:
                        poured_map[pours_pid] = (rec, d)
            except Exception:
                continue

    for pid, (prec, pd) in pours_map.items():
        outline_polys = decode_v3_path(pd.get("path"), MIL_TO_MM)
        poured_entry = poured_map.get(pid)
        fills: list[list[tuple[float, float]]] = []
        fill_regions: list[PourPolygon] = []
        poured_ticket: int | None = None
        stale = False
        if poured_entry is not None:
            pr, pd_filled = poured_entry
            poured_ticket = pr.ticket
            stale = poured_ticket < prec.ticket
            for pf in pd_filled.get("pourFill") or []:
                if not isinstance(pf, dict) or not pf.get("fill", True):
                    continue
                raw_path = pf.get("path")
                # 实测 POURED.pourFill[].path 单位为 10 mil (0.254 mm)，且 path[0] 为外环，path[1:] 为内洞
                if isinstance(raw_path, list) and raw_path and isinstance(raw_path[0], list):
                    rings = [decode_v3_path(sub, SCH_UNIT_TO_MM) for sub in raw_path]
                    outer_list = rings[0] if rings and rings[0] else []
                    holes_list = [hpoly for ring_group in rings[1:] for hpoly in ring_group]
                    for opoly in outer_list:
                        fills.append(opoly)
                        fill_regions.append(PourPolygon(outer=opoly, holes=holes_list))
                else:
                    for opoly in decode_v3_path(raw_path, SCH_UNIT_TO_MM):
                        fills.append(opoly)
                        fill_regions.append(PourPolygon(outer=opoly, holes=[]))
        else:
            stale = True

        snap.pours.append(
            PourInfo(
                pour_id=pid,
                layer_id=int(pd.get("layerId", 1) or 1),
                name=str(pd.get("name", "")),
                net=str(pd.get("netName", "")),
                pour_ticket=prec.ticket,
                poured_ticket=poured_ticket,
                stale_poured=stale,
                outline_pts_mm=outline_polys[0] if outline_polys else [],
                fill_polygons_mm=fills,
                fill_regions=fill_regions,
                source_file=pcb_path.as_posix(),
                source_doc_uuid=pcb_scope.uuid,
            )
        )

    return snap
