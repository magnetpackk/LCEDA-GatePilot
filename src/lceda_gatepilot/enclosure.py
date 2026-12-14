"""S6 机电协同参数化 3D 外壳（OpenSCAD `.scad`）生成引擎：读取真实 PCB 板框、孔位与边缘器件。"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import __version__
from .autofix import GATEPILOT_MARKER
from .eprj3_parser import parse_eprj3_project
from .geometry import bbox_of_points
from .models import ComponentInfo, ProjectSnapshot
from .wish import ensure_safe_output_dir, ensure_writable_artifacts, find_writable_journey, update_journey_stage


@dataclass
class DetectedHoleFeature:
    kind: str  # ACOUSTIC_PORT | MOUNTING_HOLE
    x_mm: float
    y_mm: float
    diameter_mm: float
    related_component: str = ""
    note: str = ""


@dataclass
class SideCutoutFeature:
    designator: str
    edge: str  # LEFT | RIGHT | TOP_EDGE | BOTTOM_EDGE
    side: str  # TOP | BOTTOM
    center_x_mm: float
    center_y_mm: float
    opening_width_mm: float
    opening_height_mm: float
    z_offset_from_pcb_top_mm: float
    reason: str


@dataclass
class TopCutoutFeature:
    designator: str
    kind: str  # ACOUSTIC_PORT | SWITCH_SLOT
    center_x_mm: float
    center_y_mm: float
    width_mm: float
    height_mm: float
    note: str


@dataclass
class EnclosureResult:
    project_name: str
    project_tree_sha256: str
    out_dir: str
    scad_path: str
    manifest_path: str
    guide_path: str
    pcb_width_mm: float
    pcb_height_mm: float
    outer_width_mm: float
    outer_height_mm: float
    outer_total_height_mm: float
    outline_vertex_count: int
    holes: list[DetectedHoleFeature] = field(default_factory=list)
    side_cutouts: list[SideCutoutFeature] = field(default_factory=list)
    top_cutouts: list[TopCutoutFeature] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _normalize_outline(snap: ProjectSnapshot) -> tuple[list[tuple[float, float]], float, float, float, float]:
    pts = list(snap.board_outline_mm or [])
    if len(pts) < 3:
        if snap.board_bbox_mm is None:
            raise ValueError("工程缺少有效板框（board_outline_mm 与 board_bbox_mm 均为空），无法生成贴合 3D 外壳")
        x0, y0, x1, y1 = snap.board_bbox_mm
        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]

    min_x, min_y, max_x, max_y = bbox_of_points(pts)
    norm: list[tuple[float, float]] = []
    for px, py in pts:
        nx = round(px - min_x, 3)
        ny = round(py - min_y, 3)
        if not norm or math.hypot(nx - norm[-1][0], ny - norm[-1][1]) > 1e-3:
            norm.append((nx, ny))
    if len(norm) >= 2 and math.hypot(norm[0][0] - norm[-1][0], norm[0][1] - norm[-1][1]) <= 1e-3:
        norm.pop()
    if len(norm) < 3:
        raise ValueError("规范化后板框顶点数不足 3 个，无法生成有效封闭外壳")
    return norm, min_x, min_y, round(max_x - min_x, 3), round(max_y - min_y, 3)


def _classify_holes(snap: ProjectSnapshot, min_x: float, min_y: float) -> tuple[list[DetectedHoleFeature], list[TopCutoutFeature]]:
    holes_out: list[DetectedHoleFeature] = []
    top_cuts: list[TopCutoutFeature] = []
    mic_comps = [
        c
        for c in snap.components
        if not c.dnp and ("MIC" in c.designator.upper() or "MIC" in c.device_name.upper() or "麦克风" in c.device_name)
    ]
    for idx, h in enumerate(snap.holes, 1):
        if h.kind == "NPTH_LOCATOR":
            continue
        rx = round(h.x_mm - min_x, 3)
        ry = round(h.y_mm - min_y, 3)
        dia = round(max(h.width_mm, h.height_mm), 3)
        near_mic = next(
            (m for m in mic_comps if math.hypot(m.x_mm - h.x_mm, m.y_mm - h.y_mm) <= 5.0),
            None,
        )
        if near_mic is not None:
            holes_out.append(
                DetectedHoleFeature(
                    kind="ACOUSTIC_PORT",
                    x_mm=rx,
                    y_mm=ry,
                    diameter_mm=dia,
                    related_component=near_mic.designator,
                    note=f"邻近音频/麦克风器件 `{near_mic.designator}`，自动归类为顶盖声学拾音/散热孔",
                )
            )
            top_cuts.append(
                TopCutoutFeature(
                    designator=f"{near_mic.designator}_PORT_{idx}",
                    kind="ACOUSTIC_PORT",
                    center_x_mm=rx,
                    center_y_mm=ry,
                    width_mm=dia,
                    height_mm=dia,
                    note="顶盖对齐 PCB 拾音开孔",
                )
            )
        else:
            holes_out.append(
                DetectedHoleFeature(
                    kind="MOUNTING_HOLE",
                    x_mm=rx,
                    y_mm=ry,
                    diameter_mm=dia,
                    related_component=h.designator or f"HOLE_{idx}",
                    note="底壳自动生成同心定位螺丝柱（紧固孔径匹配）",
                )
            )
    return holes_out, top_cuts


def _detect_edge_and_top_features(
    snap: ProjectSnapshot,
    min_x: float,
    min_y: float,
    pcb_w: float,
    pcb_h: float,
) -> tuple[list[SideCutoutFeature], list[TopCutoutFeature]]:
    side_cuts: list[SideCutoutFeature] = []
    top_cuts: list[TopCutoutFeature] = []
    edge_thresh_mm = 4.5

    for comp in snap.components:
        if comp.dnp or comp.exclude_from_bom:
            continue
        des = comp.designator.upper()
        desc = f"{comp.footprint_name} {comp.device_name} {comp.manufacturer_part}".upper()
        rx = round(comp.x_mm - min_x, 3)
        ry = round(comp.y_mm - min_y, 3)

        is_usb = any(k in des or k in desc for k in ("USB", "TYPE-C", "TYPEC"))
        is_side_sw = des.startswith(("SW", "K", "KEY")) and any(k in desc for k in ("MSK-", "侧按", "SIDE", "TACT", "SMD"))
        is_slide_sw = des.startswith(("SW", "K")) and any(k in desc for k in ("SS-12D", "SS12D", "拨动", "SLIDE"))
        is_ext_conn = des.startswith(("J", "USB")) and not is_usb

        if is_slide_sw:
            top_cuts.append(
                TopCutoutFeature(
                    designator=comp.designator,
                    kind="SWITCH_SLOT",
                    center_x_mm=rx,
                    center_y_mm=ry,
                    width_mm=9.8,
                    height_mm=5.0,
                    note=f"拨动总开关 `{comp.designator}` 顶面拨柄窗（可在 .scad 参数中一键关闭）",
                )
            )

        if not (is_usb or is_side_sw or is_ext_conn):
            continue

        # 判断离哪条边最近
        dists = {
            "LEFT": rx,
            "RIGHT": pcb_w - rx,
            "BOTTOM_EDGE": ry,
            "TOP_EDGE": pcb_h - ry,
        }
        closest_edge, closest_d = min(dists.items(), key=lambda kv: kv[1])
        if closest_d > edge_thresh_mm:
            continue

        if is_usb:
            ow, oh, reason = 10.5, 4.8, "Type-C / USB 接口侧壁穿孔"
        elif is_side_sw:
            ow, oh, reason = 7.6, 4.4, "侧按轻触按键操作窗口"
        else:
            ow, oh, reason = 10.0, 6.8, "近板边接插件预留外接线窗口"

        z_off = 0.0 if comp.side == "TOP" else -4.0
        side_cuts.append(
            SideCutoutFeature(
                designator=comp.designator,
                edge=closest_edge,
                side=comp.side,
                center_x_mm=rx,
                center_y_mm=ry,
                opening_width_mm=ow,
                opening_height_mm=oh,
                z_offset_from_pcb_top_mm=z_off,
                reason=reason,
            )
        )

    return side_cuts, top_cuts


def _sanitize_scad_comment(text: Any) -> str:
    return re.sub(r"[\r\n]+", " ", str(text or "")).strip()


def _render_scad_source(
    result: EnclosureResult,
    outline: list[tuple[float, float]],
    wall_mm: float,
    clearance_mm: float,
    pcb_thickness_mm: float,
    top_cavity_mm: float,
    bottom_cavity_mm: float,
) -> str:
    pts_str = ", ".join(f"[{px:.3f}, {py:.3f}]" for px, py in outline)
    mounting_holes = [h for h in result.holes if h.kind == "MOUNTING_HOLE"]

    scad: list[str] = [
        f"// =============================================================================",
        f"// {_sanitize_scad_comment(result.project_name)} - LCEDA-GatePilot 参数化机电协同 3D 外壳",
        f"// 工程指纹 SHA-256: {result.project_tree_sha256}",
        f"// 实测 PCB 板框: {result.pcb_width_mm:.2f} mm x {result.pcb_height_mm:.2f} mm ({len(outline)} 个边界顶点)",
        f"// =============================================================================",
        "",
        "$fn = 36;",
        "",
        "// --- 可自定义参数区（直接修改即可适配不同 3D 打印机与装配需求）---",
        'part = "both"; // 可选: "both"(装配视图) | "print_layout"(底壳+上盖平铺打印) | "bottom" | "top" | "pcb_preview"',
        f"wall = {wall_mm:.2f};                // 外壳壁厚 (mm)",
        f"clearance = {clearance_mm:.2f};          // PCB 与壳体内壁单边装配公差 (mm，PLA/光敏树脂建议 0.20~0.30)",
        f"pcb_t = {pcb_thickness_mm:.2f};              // PCB 板厚 (mm，默认 1.6mm)",
        f"bottom_cavity = {bottom_cavity_mm:.2f};     // PCB 底面下方净空高度 (mm，给底层焊脚/器件留空)",
        f"top_cavity = {top_cavity_mm:.2f};       // PCB 顶面上方净空高度 (mm)",
        "base_floor = 1.80;         // 底壳底板厚度 (mm)",
        "lid_roof = 1.80;           // 上盖顶板厚度 (mm)",
        "lip_height = 2.00;         // 上下盖止口嵌合高度 (mm)",
        "ledge_inset = 1.20;        // PCB 内撑台阶宽度 (mm)",
        "enable_side_cutouts = true;",
        "enable_top_switch_cutouts = true;",
        "enable_acoustic_ports = true;",
        "",
        f"pcb_w = {result.pcb_width_mm:.3f};",
        f"pcb_h = {result.pcb_height_mm:.3f};",
        f"pcb_outline = [{pts_str}];",
        "",
        "pcb_z0 = base_floor + bottom_cavity;",
        "pcb_z1 = pcb_z0 + pcb_t;",
        "shell_h_bottom = pcb_z1 + 1.0;",
        "shell_total_h = pcb_z1 + top_cavity + lid_roof;",
        "",
        "module pcb_2d() {",
        "    polygon(points = pcb_outline);",
        "}",
        "",
        "module outer_2d(extra = 0) {",
        "    offset(r = clearance + wall + extra) pcb_2d();",
        "}",
        "",
        "module inner_2d(extra = 0) {",
        "    offset(r = clearance + extra) pcb_2d();",
        "}",
        "",
        "module pcb_preview_solid() {",
        '    color("#1b7f4b", 0.85)',
        "    translate([0, 0, pcb_z0])",
        "    linear_extrude(height = pcb_t)",
        "    pcb_2d();",
        "}",
        "",
        "module side_cutout_volumes() {",
        "    if (enable_side_cutouts) {",
    ]

    for sc in result.side_cutouts:
        cut_depth = wall_mm + clearance_mm + 4.0
        z_center = f"pcb_z1 + ({sc.z_offset_from_pcb_top_mm:.2f})"
        if sc.edge == "LEFT":
            scad.append(
                f"        // {_sanitize_scad_comment(sc.designator)}: {_sanitize_scad_comment(sc.reason)} ({_sanitize_scad_comment(sc.edge)})"
            )
            scad.append(
                f"        translate([-clearance - wall - 1.5, {sc.center_y_mm - sc.opening_width_mm / 2:.3f}, {z_center}]) "
                f"cube([{cut_depth:.2f}, {sc.opening_width_mm:.2f}, {sc.opening_height_mm:.2f}]);"
            )
        elif sc.edge == "RIGHT":
            scad.append(
                f"        // {_sanitize_scad_comment(sc.designator)}: {_sanitize_scad_comment(sc.reason)} ({_sanitize_scad_comment(sc.edge)})"
            )
            scad.append(
                f"        translate([pcb_w - 2.0, {sc.center_y_mm - sc.opening_width_mm / 2:.3f}, {z_center}]) "
                f"cube([{cut_depth:.2f}, {sc.opening_width_mm:.2f}, {sc.opening_height_mm:.2f}]);"
            )
        elif sc.edge == "BOTTOM_EDGE":
            scad.append(
                f"        // {_sanitize_scad_comment(sc.designator)}: {_sanitize_scad_comment(sc.reason)} ({_sanitize_scad_comment(sc.edge)})"
            )
            scad.append(
                f"        translate([{sc.center_x_mm - sc.opening_width_mm / 2:.3f}, -clearance - wall - 1.5, {z_center}]) "
                f"cube([{sc.opening_width_mm:.2f}, {cut_depth:.2f}, {sc.opening_height_mm:.2f}]);"
            )
        elif sc.edge == "TOP_EDGE":
            scad.append(
                f"        // {_sanitize_scad_comment(sc.designator)}: {_sanitize_scad_comment(sc.reason)} ({_sanitize_scad_comment(sc.edge)})"
            )
            scad.append(
                f"        translate([{sc.center_x_mm - sc.opening_width_mm / 2:.3f}, pcb_h - 2.0, {z_center}]) "
                f"cube([{sc.opening_width_mm:.2f}, {cut_depth:.2f}, {sc.opening_height_mm:.2f}]);"
            )

    scad.extend(
        [
            "    }",
            "}",
            "",
            "module bottom_shell() {",
            "    difference() {",
            "        union() {",
            "            // 外壳底壁 + 侧壁",
            "            difference() {",
            "                linear_extrude(height = shell_h_bottom) outer_2d();",
            "                translate([0, 0, base_floor])",
            "                    linear_extrude(height = shell_h_bottom) inner_2d();",
            "            }",
            "            // PCB 四周内撑台阶（托住板边并留出底层焊点空腔）",
            "            translate([0, 0, base_floor])",
            "            difference() {",
            "                linear_extrude(height = bottom_cavity) inner_2d();",
            "                translate([0, 0, -0.1])",
            "                    linear_extrude(height = bottom_cavity + 0.2) offset(delta = -ledge_inset) pcb_2d();",
            "            }",
        ]
    )

    for mh in mounting_holes:
        boss_d = max(mh.diameter_mm + 3.0, 5.4)
        scad.append(
            f"            // 定位螺丝柱 ({_sanitize_scad_comment(mh.related_component)})"
        )
        scad.append(
            f"            translate([{mh.x_mm:.3f}, {mh.y_mm:.3f}, base_floor]) "
            f"cylinder(d = {boss_d:.2f}, h = bottom_cavity);"
        )

    scad.extend(
        [
            "        }",
            "        // 扣除螺丝通孔与侧壁接口开窗",
        ]
    )

    for mh in mounting_holes:
        pilot_d = max(1.6, mh.diameter_mm - 0.5)
        scad.append(
            f"        translate([{mh.x_mm:.3f}, {mh.y_mm:.3f}, -0.1]) "
            f"cylinder(d = {pilot_d:.2f}, h = bottom_cavity + base_floor + 0.5);"
        )

    scad.extend(
        [
            "        // 止口内阶",
            "        translate([0, 0, shell_h_bottom - lip_height])",
            "        difference() {",
            "            linear_extrude(height = lip_height + 0.2) outer_2d(0.2);",
            "            translate([0, 0, -0.1]) linear_extrude(height = lip_height + 0.4) offset(r = clearance + wall * 0.5) pcb_2d();",
            "        }",
            "        side_cutout_volumes();",
            "    }",
            "}",
            "",
            "module top_lid() {",
            "    lid_h = shell_total_h - (shell_h_bottom - lip_height);",
            "    difference() {",
            "        union() {",
            "            translate([0, 0, shell_h_bottom - lip_height])",
            "            difference() {",
            "                linear_extrude(height = lid_h) outer_2d();",
            "                translate([0, 0, -0.1])",
            "                    linear_extrude(height = lid_h - lid_roof + 0.1) inner_2d();",
            "            }",
            "        }",
            "        // 外阶匹配止口",
            "        translate([0, 0, shell_h_bottom - lip_height - 0.1])",
            "        linear_extrude(height = lip_height + 0.1)",
            "            offset(r = clearance + wall * 0.5 + 0.12) pcb_2d();",
            "        side_cutout_volumes();",
        ]
    )

    for tc in result.top_cutouts:
        if tc.kind == "ACOUSTIC_PORT":
            scad.extend(
                [
                    f"        if (enable_acoustic_ports)",
                    f"            translate([{tc.center_x_mm:.3f}, {tc.center_y_mm:.3f}, shell_total_h - lid_roof - 1.0]) "
                    f"cylinder(d = {tc.width_mm + 0.4:.2f}, h = lid_roof + 2.0);",
                ]
            )
        elif tc.kind == "SWITCH_SLOT":
            scad.extend(
                [
                    f"        if (enable_top_switch_cutouts)",
                    f"            translate([{tc.center_x_mm - tc.width_mm / 2:.3f}, {tc.center_y_mm - tc.height_mm / 2:.3f}, shell_total_h - lid_roof - 1.0]) "
                    f"cube([{tc.width_mm:.2f}, {tc.height_mm:.2f}, lid_roof + 2.0]);",
                ]
            )

    scad.extend(
        [
            "    }",
            "}",
            "",
            'if (part == "bottom") {',
            '    color("#3b82f6", 0.92) bottom_shell();',
            '} else if (part == "top") {',
            '    color("#94a3b8", 0.88) top_lid();',
            '} else if (part == "pcb_preview") {',
            "    pcb_preview_solid();",
            '} else if (part == "print_layout") {',
            '    color("#3b82f6", 0.92) bottom_shell();',
            "    translate([pcb_w + 15, 0, shell_total_h])",
            "    rotate([180, 0, 0])",
            '    color("#94a3b8", 0.88) top_lid();',
            "} else {",
            '    color("#3b82f6", 0.92) bottom_shell();',
            '    translate([0, 0, 0]) color("#94a3b8", 0.55) top_lid();',
            "    pcb_preview_solid();",
            "}",
            "",
        ]
    )
    return "\n".join(scad)


def generate_enclosure(
    project_dir: str | Path,
    out_dir: str | Path,
    *,
    wall_mm: float = 2.0,
    clearance_mm: float = 0.25,
    pcb_thickness_mm: float = 1.6,
    top_cavity_mm: float = 10.0,
    bottom_cavity_mm: float = 5.0,
    journey_path: str | Path | None = None,
    force_overwrite: bool = False,
) -> EnclosureResult:
    """Generate a parametric OpenSCAD 3D enclosure aligned to real `.epcb2` outline, holes, and edges."""
    dimensions = (wall_mm, pcb_thickness_mm, top_cavity_mm, bottom_cavity_mm)
    if not all(math.isfinite(value) and value > 0 for value in dimensions) or not (
        math.isfinite(clearance_mm) and clearance_mm >= 0
    ):
        raise ValueError("外壳壁厚、板厚和净空高度必须为有限正数，装配公差必须为有限非负数")

    src = Path(project_dir).resolve()
    dst = ensure_safe_output_dir(out_dir)
    if src == dst or dst.is_relative_to(src) or src.is_relative_to(dst):
        raise ValueError(f"out_dir ({dst}) 与原工程目录 ({src}) 不得重叠")
    if dst.exists() and any(dst.iterdir()) and not (dst / GATEPILOT_MARKER).is_file() and not force_overwrite:
        raise ValueError(f"目标输出目录 {dst} 非空且非 GatePilot 产物目录；请换新目录或启用 --force-overwrite")

    jp = find_writable_journey(Path(journey_path) if journey_path else dst.parent / "project_journey.json", src)
    snap = parse_eprj3_project(src)
    if jp is not None:
        raw_jp = json.loads(jp.read_text(encoding="utf-8"))
        s4_row = next((s for s in (raw_jp.get("stages") or []) if s.get("stage_id") == "S4"), None)
        if s4_row and s4_row.get("source_sha256") and s4_row.get("source_sha256") != snap.project_tree_sha256:
            update_journey_stage(
                jp,
                "S4",
                "awaiting_confirmation",
                summary="工程文件自 S4 确认后发生变更，已失效，需重新执行门禁确认",
                approval_status="pending_confirmation",
            )
            raise ValueError(
                f"当前工程指纹 ({snap.project_tree_sha256[:12]}) 与 S4 已确认指纹 ({str(s4_row['source_sha256'])[:12]}) 不一致；请先重新通过 S4 门禁并确认后再生成 3D 外壳"
            )
        elif s4_row and s4_row.get("approval_status") == "pending_confirmation":
            raise ValueError("S4 门禁处于待重新确认状态 (pending_confirmation)，请先重新通过 S4 门禁并确认后再生成 3D 外壳")
    outline, min_x, min_y, pcb_w, pcb_h = _normalize_outline(snap)
    holes_feat, hole_top_cuts = _classify_holes(snap, min_x, min_y)
    side_cuts, sw_top_cuts = _detect_edge_and_top_features(snap, min_x, min_y, pcb_w, pcb_h)
    top_cuts = hole_top_cuts + sw_top_cuts

    outer_w = round(pcb_w + 2 * (clearance_mm + wall_mm), 2)
    outer_h = round(pcb_h + 2 * (clearance_mm + wall_mm), 2)
    outer_total_h = round(1.8 + bottom_cavity_mm + pcb_thickness_mm + top_cavity_mm + 1.8, 2)

    marker_file = dst / GATEPILOT_MARKER
    scad_file = dst / "enclosure.scad"
    manifest_file = dst / "enclosure_manifest.json"
    guide_file = dst / "enclosure_guide.md"
    ensure_writable_artifacts(marker_file, scad_file, manifest_file, guide_file)
    dst.mkdir(parents=True, exist_ok=True)
    marker_file.write_text("LCEDA-GatePilot workspace\n", encoding="utf-8")

    res = EnclosureResult(
        project_name=snap.project_name,
        project_tree_sha256=snap.project_tree_sha256,
        out_dir=dst.as_posix(),
        scad_path=scad_file.as_posix(),
        manifest_path=manifest_file.as_posix(),
        guide_path=guide_file.as_posix(),
        pcb_width_mm=pcb_w,
        pcb_height_mm=pcb_h,
        outer_width_mm=outer_w,
        outer_height_mm=outer_h,
        outer_total_height_mm=outer_total_h,
        outline_vertex_count=len(outline),
        holes=holes_feat,
        side_cutouts=side_cuts,
        top_cutouts=top_cuts,
    )

    scad_file.write_text(
        _render_scad_source(res, outline, wall_mm, clearance_mm, pcb_thickness_mm, top_cavity_mm, bottom_cavity_mm),
        encoding="utf-8",
    )
    manifest_file.write_text(json.dumps(res.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    guide_lines: list[str] = [
        f"# {snap.project_name} — 3D 外壳导出、打印与装壳指南（S6）",
        "",
        f"- **生成工具**：`LCEDA-GatePilot v{__version__}`",
        f"- **PCB 实测尺寸**：`{pcb_w:.2f} x {pcb_h:.2f} mm`（已提取 **{len(outline)}** 个圆角/异形轮廓点，彻底告别硬编码方盒）",
        f"- **外壳外尺寸**：`{outer_w:.2f} x {outer_h:.2f} x {outer_total_h:.2f} mm`（单边装配公差 `{clearance_mm} mm`）",
        "",
        "## 一、已自动识别并写入外壳的机电特征",
        "",
    ]
    if holes_feat:
        guide_lines.append("### 1. PCB 开孔特征")
        for hf in holes_feat:
            guide_lines.append(f"- `{hf.kind}` @ `({hf.x_mm:.2f}, {hf.y_mm:.2f}) mm` 孔径 `{hf.diameter_mm:.2f} mm` — {hf.note}")
        guide_lines.append("")
    if side_cuts:
        guide_lines.append("### 2. 侧壁按键与接口开窗")
        for sc in side_cuts:
            guide_lines.append(
                f"- `{sc.designator}` (`{sc.edge}`, {sc.side}面) @ `({sc.center_x_mm:.2f}, {sc.center_y_mm:.2f}) mm` → 开窗 `{sc.opening_width_mm:.1f} x {sc.opening_height_mm:.1f} mm`（{sc.reason}）"
            )
        guide_lines.append("")
    if top_cuts:
        guide_lines.append("### 3. 顶盖功能开孔")
        for tc in top_cuts:
            guide_lines.append(
                f"- `{tc.designator}` (`{tc.kind}`) @ `({tc.center_x_mm:.2f}, {tc.center_y_mm:.2f}) mm` — {tc.note}"
            )
        guide_lines.append("")

    guide_lines.extend(
        [
            "## 二、如何导出 STL 去 3D 打印（嘉立创三维猴 / 桌面打印通用）",
            "",
            f"1. 下载免费开源软件 **OpenSCAD**（https://openscad.org/），打开 `{scad_file.name}`；",
            "2. 先保持 `part = \"both\";` 按 `F5` 预览底壳、PCB、上盖的嵌合与开孔对齐情况；",
            "3. 将第 11 行分别改为 `part = \"bottom\";` 与 `part = \"top\";`（或直接用 `part = \"print_layout\";`），按 `F6` 渲染后导出 `.stl`；",
            "4. 若上传 **嘉立创三维猴 3D 打印**：",
            "   - **性价比首选**：白色/灰色 `9000R` 光敏树脂（表面光滑、壁厚 `2.0mm`、公差 `0.25mm` 恰好合适，几元到十几元即可打印全套）；",
            "   - **耐摔耐用**：尼龙 `MJF` / `PA12`（适合随身按键频繁按压）。",
            "",
        ]
    )
    guide_file.write_text("\n".join(guide_lines), encoding="utf-8")

    if jp is not None:
        update_journey_stage(
            jp,
            "S6",
            "completed",
            artifacts=[scad_file.as_posix(), guide_file.as_posix()],
            summary=f"已基于 {len(outline)} 点轮廓生成参数化 3D 外壳 ({outer_w:.1f}x{outer_h:.1f}x{outer_total_h:.1f}mm)",
            source_sha256=snap.project_tree_sha256,
        )
    return res
