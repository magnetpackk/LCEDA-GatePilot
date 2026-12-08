"""Deterministic 5-gate extended DFM engine (G1-G5) aligned with ADR-001."""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from .geometry import (
    bbox_of_points,
    bboxes_overlap,
    dist_point_to_pour,
    dist_point_to_polygon,
    dist_polygon_to_polygon,
    dist_polygon_to_pour,
    dist_segment_to_polygon,
    pad_polygon,
    sample_slot_polygon,
    text_bbox_polygon,
)
from .models import ComponentInfo, PadInfo, ProjectSnapshot, SilkItem

LCSC_PART_RE = re.compile(r"^C\d+$", re.IGNORECASE)


@dataclass
class RuleProfile:
    """Versioned manufacturing rule profile (default: JLCPCB 4-layer ENIG/HASL baseline)."""

    name: str = "jlcpcb_4l_standard_v1"
    default_solder_mask_exp_mm: float = 0.0508  # +2 mil single-sided default
    silk_tangency_tol_mm: float = 0.005
    via_to_mask_block_mm: float = 0.08
    via_to_mask_warn_mm: float = 0.12
    npth_copper_block_mm: float = 0.20  # JLCPCB NPTH-to-track 0.20mm hard floor
    npth_copper_warn_mm: float = 0.25
    rf_keepout_ignore_nets: tuple[str, ...] = ()
    rf_keepout_ignore_components: tuple[str, ...] = ()
    bom_allow_missing_prefixes: tuple[str, ...] = ("J", "SW", "H", "MH", "TP", "ANT", "SPK", "MIC")
    bom_allow_missing_keywords: tuple[str, ...] = (
        "esp32",
        "inmp441",
        "max98357",
        "tp4057",
        "lipo",
        "fpc-12p",
        "breakout",
        "pin header",
    )

    def validate(self) -> None:
        nums = (
            ("default_solder_mask_exp_mm", self.default_solder_mask_exp_mm),
            ("silk_tangency_tol_mm", self.silk_tangency_tol_mm),
            ("via_to_mask_block_mm", self.via_to_mask_block_mm),
            ("via_to_mask_warn_mm", self.via_to_mask_warn_mm),
            ("npth_copper_block_mm", self.npth_copper_block_mm),
            ("npth_copper_warn_mm", self.npth_copper_warn_mm),
        )
        for field_name, val in nums:
            if not math.isfinite(val) or val < 0.0:
                raise ValueError(f"规则参数 {field_name}={val} 必须为有限非负数")
        if self.via_to_mask_block_mm > self.via_to_mask_warn_mm:
            raise ValueError("via_to_mask_block_mm 不能大于 via_to_mask_warn_mm")
        if self.npth_copper_block_mm > self.npth_copper_warn_mm:
            raise ValueError("npth_copper_block_mm 不能大于 npth_copper_warn_mm")


@dataclass
class DfmFinding:
    rule_id: str  # G1_SILK_OVER_PAD | G2_VIA_TO_MASK | G3_RF_KEEPOUT | G4_NPTH_CLEARANCE | G5_BOM_LCSC | INTEGRITY
    severity: str  # BLOCK | CONDITIONAL_PASS | INFO | INCOMPLETE
    message: str
    target: str
    measured_mm: float | None = None
    threshold_mm: float | None = None
    x_mm: float | None = None
    y_mm: float | None = None
    layer_id: int | None = None
    confidence: str = "EXACT_GEOMETRY"
    auto_fixable: bool = False
    source_file: str = ""
    source_doc_uuid: str = ""
    source_id: str = ""
    source_ticket: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class GateSummary:
    rule_id: str
    status: str  # PASS | CONDITIONAL_PASS | BLOCK | INCOMPLETE
    block_count: int = 0
    warn_count: int = 0
    info_count: int = 0
    incomplete_count: int = 0
    min_measured_mm: float | None = None


@dataclass
class DfmReport:
    project_name: str
    rule_profile: str
    verdict: str  # PASS | CONDITIONAL_PASS | BLOCK | INCOMPLETE
    gates: dict[str, GateSummary] = field(default_factory=dict)
    findings: list[DfmFinding] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_name": self.project_name,
            "rule_profile": self.rule_profile,
            "verdict": self.verdict,
            "gates": {k: asdict(v) for k, v in self.gates.items()},
            "findings": [asdict(f) for f in self.findings],
            "metrics": self.metrics,
        }


def _pad_mask_layers(pad: PadInfo, default_exp_mm: float) -> list[tuple[int, float]]:
    """Return (silk_layer_id_on_same_side, mask_expansion_mm) for exposed pad."""
    if not pad.plated and pad.width_mm < 0.05 and pad.height_mm < 0.05:
        return []
    out: list[tuple[int, float]] = []
    if pad.layer_id in (1, 12):
        exp = pad.top_solder_exp_mm if pad.top_solder_exp_mm is not None else default_exp_mm
        if pad.width_mm + 2.0 * exp > 0.01 and pad.height_mm + 2.0 * exp > 0.01:
            out.append((3, exp))
    if pad.layer_id in (2, 12):
        exp = pad.bottom_solder_exp_mm if pad.bottom_solder_exp_mm is not None else default_exp_mm
        if pad.width_mm + 2.0 * exp > 0.01 and pad.height_mm + 2.0 * exp > 0.01:
            out.append((4, exp))
    return out


def _silk_item_polygons(item: SilkItem) -> list[tuple[list[tuple[float, float]], str]]:
    if item.kind == "segment":
        dx = item.x2_mm - item.x_mm
        dy = item.y2_mm - item.y_mm
        length = math.hypot(dx, dy)
        angle = math.degrees(math.atan2(dy, dx)) if length > 1e-9 else 0.0
        poly = pad_polygon(
            (item.x_mm + item.x2_mm) / 2.0,
            (item.y_mm + item.y2_mm) / 2.0,
            length + item.width_mm,
            max(0.05, item.width_mm),
            angle,
            "RECT",
        )
        return [(poly, "EXACT_VECTOR")] if poly else []
    if item.kind == "polyline" and len(item.points_mm) >= 2:
        out: list[tuple[list[tuple[float, float]], str]] = []
        pts = item.points_mm
        for i in range(len(pts) - 1):
            x1, y1 = pts[i]
            x2, y2 = pts[i + 1]
            dx, dy = x2 - x1, y2 - y1
            length = math.hypot(dx, dy)
            angle = math.degrees(math.atan2(dy, dx)) if length > 1e-9 else 0.0
            poly = pad_polygon((x1 + x2) / 2.0, (y1 + y2) / 2.0, length + item.width_mm, max(0.05, item.width_mm), angle, "RECT")
            if poly:
                out.append((poly, "EXACT_VECTOR"))
        return out
    if item.kind == "text_box":
        poly = text_bbox_polygon(
            item.x_mm,
            item.y_mm,
            item.text,
            item.height_mm,
            item.angle_deg,
            origin=item.text_origin,
            stroke_width_mm=item.width_mm,
        )
        return [(poly, "TEXT_BBOX_ESTIMATE")] if poly else []
    return []


def _check_g1_silk_over_pad(snap: ProjectSnapshot, profile: RuleProfile) -> list[DfmFinding]:
    findings: list[DfmFinding] = []
    openings_by_silk_layer: dict[int, list[tuple[tuple[float, float, float, float], list[tuple[float, float]], PadInfo]]] = {3: [], 4: []}
    for comp in snap.components:
        for pad in comp.pads:
            for silk_lid, exp_mm in _pad_mask_layers(pad, profile.default_solder_mask_exp_mm):
                # 收缩超过半宽表示无阻焊开窗，跳过
                poly = pad_polygon(pad.x_mm, pad.y_mm, pad.width_mm, pad.height_mm, pad.angle_deg, pad.pad_type, expand_mm=exp_mm)
                if poly:
                    openings_by_silk_layer[silk_lid].append((bbox_of_points(poly), poly, pad))

    # 应用相切容差：向内微缩容差框用于过滤纯粹数学相切擦边（默认 0.005mm）
    tol = profile.silk_tangency_tol_mm
    for silk in snap.silk_items:
        if silk.layer_id not in openings_by_silk_layer:
            continue
        candidates = openings_by_silk_layer[silk.layer_id]
        for spoly, conf in _silk_item_polygons(silk):
            sbbox = bbox_of_points(spoly)
            hit_pad: PadInfo | None = None
            for pbbox, ppoly, pad in candidates:
                if not bboxes_overlap(sbbox, pbbox, pad=0.02):
                    continue
                if tol > 0.0:
                    shrunk_pad = pad_polygon(
                        pad.x_mm,
                        pad.y_mm,
                        pad.width_mm,
                        pad.height_mm,
                        pad.angle_deg,
                        pad.pad_type,
                        expand_mm=(
                            (pad.top_solder_exp_mm if silk.layer_id == 3 else pad.bottom_solder_exp_mm)
                            if (pad.top_solder_exp_mm is not None and silk.layer_id == 3) or (pad.bottom_solder_exp_mm is not None and silk.layer_id == 4)
                            else profile.default_solder_mask_exp_mm
                        ) - tol,
                    )
                    check_poly = shrunk_pad or ppoly
                else:
                    check_poly = ppoly
                if dist_polygon_to_polygon(spoly, check_poly) == 0.0:
                    hit_pad = pad
                    break
            if hit_pad is not None:
                is_board_text = silk.editable_board_level
                sev = "BLOCK" if (conf == "EXACT_VECTOR" and is_board_text) else "CONDITIONAL_PASS"
                findings.append(
                    DfmFinding(
                        rule_id="G1_SILK_OVER_PAD",
                        severity=sev,
                        message=(
                            f"丝印 ({silk.origin}: '{silk.text or silk.item_id}') 与 {hit_pad.designator}.{hit_pad.num} 阻焊开窗重叠"
                            + ("" if is_board_text else "（封装内固有图元，建议修库）")
                        ),
                        target=f"{hit_pad.designator}.{hit_pad.num}",
                        measured_mm=0.0,
                        threshold_mm=profile.silk_tangency_tol_mm,
                        x_mm=round(silk.x_mm, 3),
                        y_mm=round(silk.y_mm, 3),
                        layer_id=silk.layer_id,
                        confidence=conf,
                        auto_fixable=is_board_text,
                        source_file=silk.source_file,
                        source_doc_uuid=silk.source_doc_uuid,
                        source_id=silk.item_id,
                        source_ticket=silk.source_ticket,
                        extra={"origin": silk.origin, "attr_key": silk.attr_key, "comp_id": silk.comp_id},
                    )
                )
                break
    return findings


def _check_g2_via_to_mask(snap: ProjectSnapshot, profile: RuleProfile) -> list[DfmFinding]:
    findings: list[DfmFinding] = []
    pad_openings: list[tuple[int, tuple[float, float, float, float], list[tuple[float, float]], list[tuple[float, float]], PadInfo]] = []
    for comp in snap.components:
        for pad in comp.pads:
            if not pad.plated and pad.width_mm < 0.05:
                continue
            copper_poly = pad_polygon(pad.x_mm, pad.y_mm, pad.width_mm, pad.height_mm, pad.angle_deg, pad.pad_type, expand_mm=0.0)
            if not copper_poly:
                continue
            for silk_lid, exp_mm in _pad_mask_layers(pad, profile.default_solder_mask_exp_mm):
                copper_lid = 1 if silk_lid == 3 else 2
                mask_poly = pad_polygon(pad.x_mm, pad.y_mm, pad.width_mm, pad.height_mm, pad.angle_deg, pad.pad_type, expand_mm=exp_mm)
                if mask_poly:
                    pad_openings.append((copper_lid, bbox_of_points(mask_poly), mask_poly, copper_poly, pad))

    for via in snap.vias:
        vpt = (via.x_mm, via.y_mm)
        v_rad_copper = via.diameter_mm / 2.0
        for side_lid, tented, exp_mm in (
            (1, via.tented_top, via.top_solder_exp_mm),
            (2, via.tented_bottom, via.bottom_solder_exp_mm),
        ):
            v_eff_rad = v_rad_copper if tented else max(via.hole_mm / 2.0, v_rad_copper + max(0.0, exp_mm or 0.0))
            for p_lid, pbbox, ppoly, cpoly, pad in pad_openings:
                if p_lid != side_lid:
                    continue
                if not bboxes_overlap((via.x_mm, via.y_mm, via.x_mm, via.y_mm), pbbox, pad=v_eff_rad + profile.via_to_mask_warn_mm + 0.05):
                    continue
                center_dist = dist_point_to_polygon(vpt, ppoly)
                clearance = center_dist - v_eff_rad

                # 仅当过孔铜环完整落入同网铜焊盘内且孔边距焊盘边界 >=0 时才是规范盘中孔 (via-in-pad)
                via_in_copper = (
                    dist_point_to_polygon(vpt, cpoly) == 0.0
                    and min(dist_point_to_polygon((via.x_mm + dx, via.y_mm + dy), cpoly) for dx, dy in ((via.hole_mm / 2.0, 0), (-via.hole_mm / 2.0, 0), (0, via.hole_mm / 2.0), (0, -via.hole_mm / 2.0))) == 0.0
                )
                if via_in_copper and via.net and pad.net and via.net == pad.net:
                    findings.append(
                        DfmFinding(
                            rule_id="G2_VIA_TO_MASK",
                            severity="INFO",
                            message=f"同网络盘中孔 ({via.via_id}, {via.net}) 位于 {pad.designator}.{pad.num} 焊盘内",
                            target=f"{pad.designator}.{pad.num}",
                            measured_mm=0.0,
                            threshold_mm=profile.via_to_mask_warn_mm,
                            x_mm=round(via.x_mm, 3),
                            y_mm=round(via.y_mm, 3),
                            layer_id=side_lid,
                            source_file=via.source_file,
                            source_doc_uuid=via.source_doc_uuid,
                            source_id=via.via_id,
                            source_ticket=via.source_ticket,
                        )
                    )
                    continue

                if clearance < profile.via_to_mask_warn_mm:
                    same_net = bool(via.net and pad.net and via.net == pad.net)
                    sev = "BLOCK" if (clearance < profile.via_to_mask_block_mm and not same_net) else "CONDITIONAL_PASS"
                    note = "（同网紧邻，注意吸锡/立碑风险）" if same_net else "（异网过孔与焊盘阻焊桥/间距过小）"
                    findings.append(
                        DfmFinding(
                            rule_id="G2_VIA_TO_MASK",
                            severity=sev,
                            message=f"过孔 {via.via_id} ({via.net or 'NO_NET'}) 距 {pad.designator}.{pad.num} ({pad.net or 'NO_NET'}) 开窗仅 {clearance:.3f} mm {note}",
                            target=f"{pad.designator}.{pad.num}",
                            measured_mm=round(clearance, 4),
                            threshold_mm=profile.via_to_mask_warn_mm,
                            x_mm=round(via.x_mm, 3),
                            y_mm=round(via.y_mm, 3),
                            layer_id=side_lid,
                            source_file=via.source_file,
                            source_doc_uuid=via.source_doc_uuid,
                            source_id=via.via_id,
                            source_ticket=via.source_ticket,
                            extra={"tented": tented, "same_net": same_net},
                        )
                    )
    return findings


def _layer_matches_region(target_layer_id: int, region_layer_id: int, all_copper_ids: set[int]) -> bool:
    if region_layer_id == 12:
        return target_layer_id in all_copper_ids
    return target_layer_id == region_layer_id


def _check_g3_rf_keepout(snap: ProjectSnapshot, profile: RuleProfile) -> list[DfmFinding]:
    findings: list[DfmFinding] = []
    rf_regions = [r for r in snap.regions if r.is_rf_keepout and r.polygon_mm]
    if not rf_regions:
        return findings

    copper_layers = {
        lid for lid, linfo in snap.layers.items() if linfo.layer_type in ("TOP", "BOTTOM", "SIGNAL", "PLANE")
    } or {1, 2}

    plane_layers = [linfo for linfo in snap.layers.values() if linfo.is_plane and linfo.use]
    for reg in rf_regions:
        rbbox = bbox_of_points(reg.polygon_mm)

        for pl in plane_layers:
            if _layer_matches_region(pl.layer_id, reg.layer_id, copper_layers):
                findings.append(
                    DfmFinding(
                        rule_id="G3_RF_KEEPOUT",
                        severity="INCOMPLETE",
                        message=f"禁止区 {reg.name or reg.region_id} 覆盖负片内电层 {pl.layer_name} (L{pl.layer_id})，静态文件无法确定自动反焊盘挖空，请导出 Gerber 确认",
                        target=pl.layer_name,
                        layer_id=pl.layer_id,
                        confidence="STATIC_LIMITATION",
                    )
                )

        if "TRACK" in reg.prohibit_types:
            for tr in snap.tracks:
                if tr.net in profile.rf_keepout_ignore_nets:
                    continue
                if not _layer_matches_region(tr.layer_id, reg.layer_id, copper_layers):
                    continue
                d = dist_segment_to_polygon((tr.x1_mm, tr.y1_mm), (tr.x2_mm, tr.y2_mm), reg.polygon_mm)
                if d <= tr.width_mm / 2.0:
                    findings.append(
                        DfmFinding(
                            rule_id="G3_RF_KEEPOUT",
                            severity="BLOCK",
                            message=f"走线 {tr.track_id} ({tr.net or 'NO_NET'}) 在层 L{tr.layer_id} 侵入禁止区 {reg.name or reg.region_id}",
                            target=tr.net or tr.track_id,
                            measured_mm=0.0,
                            threshold_mm=0.0,
                            x_mm=round(tr.x1_mm, 3),
                            y_mm=round(tr.y1_mm, 3),
                            layer_id=tr.layer_id,
                            source_file=tr.source_file,
                            source_doc_uuid=tr.source_doc_uuid,
                            source_id=tr.track_id,
                            source_ticket=tr.track_ticket if hasattr(tr, "track_ticket") else tr.source_ticket,
                        )
                    )

        if any(t in reg.prohibit_types for t in ("COPPER", "PLANE", "POUR", "FILL")):
            for pour in snap.pours:
                if pour.net in profile.rf_keepout_ignore_nets:
                    continue
                if not _layer_matches_region(pour.layer_id, reg.layer_id, copper_layers):
                    continue
                if pour.outline_pts_mm and dist_polygon_to_polygon(pour.outline_pts_mm, reg.polygon_mm) > 0.0:
                    pass  # 若整个铺铜框完全不挨禁止区则跳过陈旧检查
                elif pour.stale_poured:
                    findings.append(
                        DfmFinding(
                            rule_id="G3_RF_KEEPOUT",
                            severity="INCOMPLETE",
                            message=f"铺铜 {pour.name} ({pour.net}) 的填充快照 POURED 已过期或缺失，无法确定禁止区实际挖空状态，请在编辑器重建铺铜",
                            target=pour.name or pour.pour_id,
                            layer_id=pour.layer_id,
                            source_file=pour.source_file,
                            source_doc_uuid=pour.source_doc_uuid,
                            source_id=pour.pour_id,
                            source_ticket=pour.pour_ticket,
                        )
                    )
                    continue

                regions_to_check = pour.fill_regions if pour.fill_regions else []
                for freg in regions_to_check:
                    if not freg.outer:
                        continue
                    fb = bbox_of_points(freg.outer)
                    if not bboxes_overlap(rbbox, fb, pad=0.02):
                        continue
                    if dist_polygon_to_pour(reg.polygon_mm, freg.outer, freg.holes) == 0.0:
                        findings.append(
                            DfmFinding(
                                rule_id="G3_RF_KEEPOUT",
                                severity="BLOCK",
                                message=f"实际铺铜填充 {pour.name} ({pour.net}) 在层 L{pour.layer_id} 侵入禁止区 {reg.name or reg.region_id}",
                                target=pour.name or pour.pour_id,
                                measured_mm=0.0,
                                threshold_mm=0.0,
                                x_mm=round(freg.outer[0][0], 3),
                                y_mm=round(freg.outer[0][1], 3),
                                layer_id=pour.layer_id,
                                source_file=pour.source_file,
                                source_doc_uuid=pour.source_doc_uuid,
                                source_id=pour.pour_id,
                                source_ticket=pour.poured_ticket or pour.pour_ticket,
                            )
                        )
                        break

        # 焊盘侵入检查（排除显式白名单器件如核心板本体）
        for comp in snap.components:
            if comp.designator in profile.rf_keepout_ignore_components:
                continue
            for pad in comp.pads:
                if pad.net in profile.rf_keepout_ignore_nets:
                    continue
                if not _layer_matches_region(pad.layer_id, reg.layer_id, copper_layers) and pad.layer_id != 12:
                    continue
                ppoly = pad_polygon(pad.x_mm, pad.y_mm, pad.width_mm, pad.height_mm, pad.angle_deg, pad.pad_type)
                if ppoly and dist_polygon_to_polygon(ppoly, reg.polygon_mm) == 0.0:
                    findings.append(
                        DfmFinding(
                            rule_id="G3_RF_KEEPOUT",
                            severity="BLOCK",
                            message=f"焊盘 {pad.designator}.{pad.num} ({pad.net or 'NO_NET'}) 侵入禁止区 {reg.name or reg.region_id}",
                            target=f"{pad.designator}.{pad.num}",
                            measured_mm=0.0,
                            threshold_mm=0.0,
                            x_mm=round(pad.x_mm, 3),
                            y_mm=round(pad.y_mm, 3),
                            layer_id=pad.layer_id,
                            source_file=pad.source_file,
                            source_doc_uuid=pad.source_doc_uuid,
                            source_id=pad.pad_id,
                            source_ticket=pad.source_ticket,
                        )
                    )

        for via in snap.vias:
            if via.net in profile.rf_keepout_ignore_nets:
                continue
            if dist_point_to_polygon((via.x_mm, via.y_mm), reg.polygon_mm) <= via.diameter_mm / 2.0:
                findings.append(
                    DfmFinding(
                        rule_id="G3_RF_KEEPOUT",
                        severity="BLOCK",
                        message=f"过孔 {via.via_id} ({via.net or 'NO_NET'}) 侵入禁止区 {reg.name or reg.region_id}",
                        target=via.net or via.via_id,
                        measured_mm=0.0,
                        threshold_mm=0.0,
                        x_mm=round(via.x_mm, 3),
                        y_mm=round(via.y_mm, 3),
                        layer_id=reg.layer_id,
                        source_file=via.source_file,
                        source_doc_uuid=via.source_doc_uuid,
                        source_id=via.via_id,
                        source_ticket=via.source_ticket,
                    )
                )

        for silk in snap.silk_items:
            if silk.designator in profile.rf_keepout_ignore_components:
                continue
            for spoly, conf in _silk_item_polygons(silk):
                if dist_polygon_to_polygon(spoly, reg.polygon_mm) == 0.0:
                    findings.append(
                        DfmFinding(
                            rule_id="G3_RF_KEEPOUT",
                            severity="CONDITIONAL_PASS",
                            message=f"丝印 ('{silk.text or silk.item_id}') 落入禁止区 {reg.name or reg.region_id}（建议移出射频天线净空区）",
                            target=silk.designator or silk.item_id,
                            measured_mm=0.0,
                            threshold_mm=0.0,
                            x_mm=round(silk.x_mm, 3),
                            y_mm=round(silk.y_mm, 3),
                            layer_id=silk.layer_id,
                            confidence=conf,
                            auto_fixable=silk.editable_board_level,
                            source_file=silk.source_file,
                            source_doc_uuid=silk.source_doc_uuid,
                            source_id=silk.item_id,
                            source_ticket=silk.source_ticket,
                            extra={"origin": silk.origin, "attr_key": silk.attr_key, "comp_id": silk.comp_id},
                        )
                    )
                    break
    return findings


def _check_g4_npth_clearance(snap: ProjectSnapshot, profile: RuleProfile) -> list[DfmFinding]:
    findings: list[DfmFinding] = []
    if not snap.holes:
        return findings

    # 若存在活动 PLANE 负片层或陈旧铺铜，G4 无法保证覆盖内电层反焊盘挖空
    for pl in snap.layers.values():
        if pl.is_plane and pl.use:
            findings.append(
                DfmFinding(
                    rule_id="G4_NPTH_CLEARANCE",
                    severity="INCOMPLETE",
                    message=f"检测到活动负片内电层 {pl.layer_name} (L{pl.layer_id})，静态解析无法校验 NPTH 在内电层的反焊盘净空",
                    target=pl.layer_name,
                    layer_id=pl.layer_id,
                    confidence="STATIC_LIMITATION",
                )
            )
    for pour in snap.pours:
        if pour.stale_poured:
            findings.append(
                DfmFinding(
                    rule_id="G4_NPTH_CLEARANCE",
                    severity="INCOMPLETE",
                    message=f"铺铜 {pour.name} ({pour.net}) 快照 POURED 已过期，G4 NPTH 铜皮净空无法完整校验",
                    target=pour.name or pour.pour_id,
                    layer_id=pour.layer_id,
                    source_file=pour.source_file,
                    source_doc_uuid=pour.source_doc_uuid,
                    source_id=pour.pour_id,
                    source_ticket=pour.pour_ticket,
                )
            )

    pad_polys: list[tuple[tuple[float, float, float, float], list[tuple[float, float]], PadInfo]] = []
    for comp in snap.components:
        for pad in comp.pads:
            if not pad.plated and pad.width_mm < 0.05:
                continue
            poly = pad_polygon(pad.x_mm, pad.y_mm, pad.width_mm, pad.height_mm, pad.angle_deg, pad.pad_type)
            if poly:
                pad_polys.append((bbox_of_points(poly), poly, pad))

    for hole in snap.holes:
        hpt = (hole.x_mm, hole.y_mm)
        is_slot = hole.hole_type == "SLOT" and abs(hole.width_mm - hole.height_mm) > 0.02
        slot_poly = sample_slot_polygon(hole.x_mm, hole.y_mm, hole.width_mm, hole.height_mm, hole.angle_deg) if is_slot else []
        h_rad = max(hole.width_mm, hole.height_mm) / 2.0
        min_clear = float("inf")
        nearest_target = ""
        min_same_comp = float("inf")

        for tr in snap.tracks:
            if is_slot and slot_poly:
                d_seg = dist_segment_to_polygon((tr.x1_mm, tr.y1_mm), (tr.x2_mm, tr.y2_mm), slot_poly)
                clear = max(0.0, d_seg - tr.width_mm / 2.0)
            else:
                d = dist_segment_to_polygon((tr.x1_mm, tr.y1_mm), (tr.x2_mm, tr.y2_mm), [hpt])
                clear = max(0.0, d - h_rad - tr.width_mm / 2.0)
            if clear < min_clear:
                min_clear = clear
                nearest_target = tr.net or tr.track_id

        for pbbox, ppoly, pad in pad_polys:
            if not bboxes_overlap((hole.x_mm, hole.y_mm, hole.x_mm, hole.y_mm), pbbox, pad=h_rad + profile.npth_copper_warn_mm + 0.1):
                continue
            if is_slot and slot_poly:
                clear = dist_polygon_to_polygon(slot_poly, ppoly)
            else:
                clear = max(0.0, dist_point_to_polygon(hpt, ppoly) - h_rad)
            if hole.comp_id and pad.comp_id == hole.comp_id:
                min_same_comp = min(min_same_comp, clear)
                continue
            if clear < min_clear:
                min_clear = clear
                nearest_target = f"{pad.designator}.{pad.num}"

        for pour in snap.pours:
            if pour.stale_poured:
                continue
            for freg in pour.fill_regions:
                if not freg.outer:
                    continue
                if is_slot and slot_poly:
                    clear = dist_polygon_to_pour(slot_poly, freg.outer, freg.holes)
                else:
                    clear = max(0.0, dist_point_to_pour(hpt, freg.outer, freg.holes) - h_rad)
                if clear < min_clear:
                    min_clear = clear
                    nearest_target = pour.name or pour.pour_id

        for via in snap.vias:
            if is_slot and slot_poly:
                clear = max(0.0, dist_point_to_polygon((via.x_mm, via.y_mm), slot_poly) - via.diameter_mm / 2.0)
            else:
                clear = max(0.0, math.hypot(via.x_mm - hole.x_mm, via.y_mm - hole.y_mm) - h_rad - via.diameter_mm / 2.0)
            if clear < min_clear:
                min_clear = clear
                nearest_target = via.via_id

        if min_same_comp < profile.npth_copper_block_mm:
            findings.append(
                DfmFinding(
                    rule_id="G4_NPTH_CLEARANCE",
                    severity="INFO",
                    message=f"封装 {hole.designator or hole.hole_id} 自带定位孔距同封装焊盘净空 {min_same_comp:.3f} mm（请复核原厂封装规范）",
                    target=hole.designator or hole.hole_id,
                    measured_mm=round(min_same_comp, 4),
                    threshold_mm=profile.npth_copper_block_mm,
                    x_mm=round(hole.x_mm, 3),
                    y_mm=round(hole.y_mm, 3),
                    layer_id=47,
                )
            )

        if min_clear < profile.npth_copper_warn_mm:
            sev = "BLOCK" if min_clear < profile.npth_copper_block_mm else "CONDITIONAL_PASS"
            findings.append(
                DfmFinding(
                    rule_id="G4_NPTH_CLEARANCE",
                    severity=sev,
                    message=f"NPTH 孔 {hole.hole_id} ({hole.width_mm:.2f}x{hole.height_mm:.2f} mm) 距铜实体 {nearest_target} 净空仅 {min_clear:.3f} mm",
                    target=hole.designator or hole.hole_id,
                    measured_mm=round(min_clear, 4),
                    threshold_mm=profile.npth_copper_block_mm,
                    x_mm=round(hole.x_mm, 3),
                    y_mm=round(hole.y_mm, 3),
                    layer_id=47,
                    source_file=hole.source_file,
                    source_doc_uuid=hole.source_doc_uuid,
                    source_id=hole.hole_id,
                    source_ticket=hole.source_ticket,
                )
            )
    return findings


def _is_module_or_exempt(comp: ComponentInfo, profile: RuleProfile) -> bool:
    if comp.dnp or comp.exclude_from_bom:
        return True
    des_upper = comp.designator.upper()
    if any(des_upper.startswith(p) and (len(des_upper) == len(p) or not des_upper[len(p)].isalpha()) for p in profile.bom_allow_missing_prefixes):
        return True
    text_blob = f"{comp.device_name} {comp.manufacturer_part}".lower()
    return any(kw in text_blob for kw in profile.bom_allow_missing_keywords)


def _check_g5_bom_lcsc(snap: ProjectSnapshot, profile: RuleProfile) -> list[DfmFinding]:
    findings: list[DfmFinding] = []
    seen_designators: dict[str, int] = {}

    for comp in snap.components:
        des = comp.designator.strip()
        if not des:
            findings.append(
                DfmFinding(
                    rule_id="G5_BOM_LCSC",
                    severity="BLOCK",
                    message=f"PCB 存在未分配位号的器件 ({comp.comp_id})",
                    target=comp.comp_id,
                    source_file=comp.source_file,
                    source_doc_uuid=comp.source_doc_uuid,
                    source_id=comp.comp_id,
                    source_ticket=comp.source_ticket,
                )
            )
            continue
        seen_designators[des] = seen_designators.get(des, 0) + 1

        if comp.dnp or comp.exclude_from_bom:
            continue
        if not comp.footprint_uuid or comp.footprint_uuid in [u.split("(")[-1].rstrip(")") for u in snap.unresolved_footprints]:
            findings.append(
                DfmFinding(
                    rule_id="G5_BOM_LCSC",
                    severity="BLOCK",
                    message=f"器件 {des} 缺失有效封装定义",
                    target=des,
                    source_file=comp.source_file,
                    source_doc_uuid=comp.source_doc_uuid,
                    source_id=comp.comp_id,
                    source_ticket=comp.source_ticket,
                )
            )

        sup = comp.supplier_part.strip()
        exempt = _is_module_or_exempt(comp, profile)
        if not sup:
            findings.append(
                DfmFinding(
                    rule_id="G5_BOM_LCSC",
                    severity="INFO" if exempt else "BLOCK",
                    message=(
                        f"{'模块/接插件 ' if exempt else ''}器件 {des} ({comp.manufacturer_part or comp.device_name}) 未填写立创商城 Supplier Part (C 编号)"
                    ),
                    target=des,
                    auto_fixable=not exempt,
                    source_file=comp.source_file,
                    source_doc_uuid=comp.source_doc_uuid,
                    source_id=comp.comp_id,
                    source_ticket=comp.source_ticket,
                    extra={"device_name": comp.device_name, "mfg_part": comp.manufacturer_part},
                )
            )
        elif not LCSC_PART_RE.match(sup):
            findings.append(
                DfmFinding(
                    rule_id="G5_BOM_LCSC",
                    severity="CONDITIONAL_PASS",
                    message=f"器件 {des} 的料号 '{sup}' 不符合标准立创编号格式 ^C\\d+$",
                    target=des,
                    auto_fixable=True,
                    source_file=comp.source_file,
                    source_doc_uuid=comp.source_doc_uuid,
                    source_id=comp.comp_id,
                    source_ticket=comp.source_ticket,
                )
            )

    for des, cnt in seen_designators.items():
        if cnt > 1:
            findings.append(
                DfmFinding(
                    rule_id="G5_BOM_LCSC",
                    severity="BLOCK",
                    message=f"PCB 位号 {des} 存在 {cnt} 个重复实例",
                    target=des,
                )
            )

    # 原理图与 PCB 双边器件、BOM 属性同步核对（过滤 Exclude from BOM / DNP，且支持多部件 U1A/U1B 合并）
    pcb_map = {c.designator: c for c in snap.components if c.designator and not c.dnp and not c.exclude_from_bom}
    sch_by_des: dict[str, list[Any]] = {}
    for s in snap.sch_components:
        if s.designator and not s.dnp and not s.exclude_from_bom:
            sch_by_des.setdefault(s.designator, []).append(s)

    if sch_by_des:
        for des in sorted(set(pcb_map) - set(sch_by_des)):
            findings.append(
                DfmFinding(
                    rule_id="G5_BOM_LCSC",
                    severity="CONDITIONAL_PASS",
                    message=f"位号 {des} 仅存在于 PCB，未在原理图活跃BOM中找到",
                    target=des,
                )
            )
        for des in sorted(set(sch_by_des) - set(pcb_map)):
            findings.append(
                DfmFinding(
                    rule_id="G5_BOM_LCSC",
                    severity="BLOCK",
                    message=f"位号 {des} 存在于原理图，但未导入 PCB",
                    target=des,
                )
            )
        for des in sorted(set(pcb_map) & set(sch_by_des)):
            p_sup = pcb_map[des].supplier_part.strip()
            s_sups = {item.supplier_part.strip() for item in sch_by_des[des]}
            if len(s_sups) > 1 or (s_sups and p_sup not in s_sups):
                findings.append(
                    DfmFinding(
                        rule_id="G5_BOM_LCSC",
                        severity="CONDITIONAL_PASS",
                        message=f"器件 {des} 的立创料号在原理图 ({sorted(s_sups)}) 与 PCB ('{p_sup}') 间不一致",
                        target=des,
                    )
                )
    return findings


def run_dfm_checks(snap: ProjectSnapshot, profile: RuleProfile | None = None) -> DfmReport:
    """Execute INTEGRITY + G1-G5 checks on a parsed ProjectSnapshot (fail-closed -> INCOMPLETE)."""
    prof = profile or RuleProfile()
    prof.validate()
    all_findings: list[DfmFinding] = []

    # 完整性前置检查（ADR-001 严禁缺证据静默 PASS）
    if not snap.pcb_file or not snap.layers:
        all_findings.append(
            DfmFinding(
                rule_id="INTEGRITY",
                severity="INCOMPLETE",
                message="工程缺少有效 PCB 文件或有效图层定义，无法执行板级 DFM 门禁",
                target="PCB_DOCUMENT",
            )
        )
    if snap.board_bbox_mm is None:
        all_findings.append(
            DfmFinding(
                rule_id="INTEGRITY",
                severity="INCOMPLETE",
                message="未解析到有效板框 OUTLINE，几何安全边界与板内验证不完整",
                target="BOARD_OUTLINE",
            )
        )
    for err in snap.parse_errors:
        all_findings.append(DfmFinding(rule_id="INTEGRITY", severity="INCOMPLETE", message=err, target="V3_PARSE"))
    for c in snap.replay_conflicts:
        all_findings.append(DfmFinding(rule_id="INTEGRITY", severity="INCOMPLETE", message=c, target="V3_REPLAY"))
    for fp_err in snap.unresolved_footprints:
        all_findings.append(
            DfmFinding(
                rule_id="INTEGRITY",
                severity="INCOMPLETE",
                message=f"未能解析嵌入式封装：{fp_err}，相关焊盘与丝印检查不完整",
                target=fp_err,
            )
        )
    for uk, cnt in snap.unknown_record_counts.items():
        all_findings.append(
            DfmFinding(
                rule_id="INTEGRITY",
                severity="INCOMPLETE",
                message=f"存在 {cnt} 条未知 V3 记录类型 '{uk}'，当前解析覆盖不完整",
                target=uk,
            )
        )
    for sk, cnt in snap.skipped_record_counts.items():
        all_findings.append(
            DfmFinding(
                rule_id="INTEGRITY",
                severity="INCOMPLETE",
                message=f"存在 {cnt} 条未建模铜/焊盘复杂图元 '{sk}'（如铜层 ARC/FILL 或孤立镀铜焊盘），请辅以客户端检查",
                target=sk,
            )
        )

    if snap.pcb_file and snap.layers:
        all_findings.extend(_check_g1_silk_over_pad(snap, prof))
        all_findings.extend(_check_g2_via_to_mask(snap, prof))
        all_findings.extend(_check_g3_rf_keepout(snap, prof))
        all_findings.extend(_check_g4_npth_clearance(snap, prof))
    all_findings.extend(_check_g5_bom_lcsc(snap, prof))

    rule_ids = ("G1_SILK_OVER_PAD", "G2_VIA_TO_MASK", "G3_RF_KEEPOUT", "G4_NPTH_CLEARANCE", "G5_BOM_LCSC")
    gates: dict[str, GateSummary] = {}
    has_integrity_inc = any(f.rule_id == "INTEGRITY" and f.severity == "INCOMPLETE" for f in all_findings)

    for rid in rule_ids:
        sub = [f for f in all_findings if f.rule_id == rid]
        b = sum(1 for f in sub if f.severity == "BLOCK")
        w = sum(1 for f in sub if f.severity == "CONDITIONAL_PASS")
        info = sum(1 for f in sub if f.severity == "INFO")
        inc = sum(1 for f in sub if f.severity == "INCOMPLETE")
        meas = [f.measured_mm for f in sub if f.measured_mm is not None]
        if b > 0:
            st = "BLOCK"
        elif inc > 0 or (has_integrity_inc and rid != "G5_BOM_LCSC"):
            st = "INCOMPLETE"
        elif w > 0:
            st = "CONDITIONAL_PASS"
        else:
            st = "PASS"
        gates[rid] = GateSummary(
            rule_id=rid,
            status=st,
            block_count=b,
            warn_count=w,
            info_count=info,
            incomplete_count=inc,
            min_measured_mm=min(meas) if meas else None,
        )

    any_inc = any(f.severity == "INCOMPLETE" for f in all_findings)
    any_block = any(f.severity == "BLOCK" for f in all_findings)
    any_warn = any(f.severity == "CONDITIONAL_PASS" for f in all_findings)

    if any_block:
        verdict = "BLOCK"
    elif any_inc:
        verdict = "INCOMPLETE"
    elif any_warn:
        verdict = "CONDITIONAL_PASS"
    else:
        verdict = "PASS"

    return DfmReport(
        project_name=snap.project_name,
        rule_profile=prof.name,
        verdict=verdict,
        gates=gates,
        findings=all_findings,
        metrics={
            "components_pcb": len(snap.components),
            "components_sch": len(snap.sch_components),
            "vias": len(snap.vias),
            "holes": len(snap.holes),
            "silk_items": len(snap.silk_items),
            "regions": len(snap.regions),
            "block_total": sum(1 for f in all_findings if f.severity == "BLOCK"),
            "warn_total": sum(1 for f in all_findings if f.severity == "CONDITIONAL_PASS"),
            "incomplete_total": sum(1 for f in all_findings if f.severity == "INCOMPLETE"),
        },
    )
