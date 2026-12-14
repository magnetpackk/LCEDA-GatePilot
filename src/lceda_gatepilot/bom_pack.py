"""S5 一键下单采购包（含新手防弹飞冗余备件）与嘉立创 PCB 打样参数卡生成器。"""

from __future__ import annotations

import csv
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import __version__
from .autofix import GATEPILOT_MARKER
from .eprj3_parser import parse_eprj3_project
from .jlc_rules import JLC_POLICY_SNAPSHOT, evaluate_jlc_free_envelope
from .models import ComponentInfo, ProjectSnapshot
from .wish import ensure_safe_output_dir, ensure_writable_artifacts, find_writable_journey, update_journey_stage

ALLOWED_SPARE_MODES = ("beginner", "standard")


@dataclass
class BomLineItem:
    item_no: int
    designators: list[str]
    supplier_part: str
    manufacturer_part: str
    value: str
    footprint: str
    unit_qty: int
    boards: int
    base_qty: int
    spare_qty: int
    order_qty: int
    solder_mode: str  # EASY_HAND | MODERATE_HAND | RECOMMEND_SMT
    library_hint: str
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MechanicalAccessoryItem:
    item: str
    spec: str
    suggested_qty: int
    source_hint: str
    reason: str


@dataclass
class PcbOrderParams:
    width_mm: float
    height_mm: float
    copper_layers: int
    min_track_mm: float | None
    min_via_hole_mm: float | None
    min_via_dia_mm: float | None
    within_100x100: bool
    recommended_thickness_mm: str
    surface_finish_advice: str
    via_covering_advice: str
    notes: list[str] = field(default_factory=list)


@dataclass
class BomPackResult:
    project_name: str
    project_tree_sha256: str
    boards: int
    spare_mode: str
    out_dir: str
    csv_path: str
    shopping_list_path: str
    pcb_order_card_path: str
    manifest_path: str
    total_active_components: int
    unique_bom_lines: int
    missing_lcsc_count: int
    dnp_count: int
    line_items: list[BomLineItem] = field(default_factory=list)
    accessories: list[MechanicalAccessoryItem] = field(default_factory=list)
    pcb_order: PcbOrderParams | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def classify_solder_difficulty(comp: ComponentInfo) -> tuple[str, str]:
    """Classify soldering friendliness based on footprint & part traits."""
    fp = (comp.footprint_name or "").upper()
    des = (comp.designator or "").upper()

    if any(k in fp for k in ("0201", "0402", "QFN", "DFN", "BGA", "WLCSP", "LQFP", "TSSOP", "FPC", "TYPE-C", "USB-C", "MSK-")):
        return "RECOMMEND_SMT", "高密度/细间距或无外露引脚，强烈建议走嘉立创 SMT 贴片"
    if any(k in fp for k in ("0603", "SOT-23", "SOD-123", "SOD-323", "SOIC", "SOP-", "TSSOP-8")):
        return "MODERATE_HAND", "中小型贴片封装；老手配助焊剂可焊，小白可备余量或走 SMT 基础库"
    if any(k in fp for k in ("HDR-TH", "CONN-TH", "SW-TH", "0805", "1206", "DIP", "TO-220")) or des.startswith(("J", "H")):
        return "EASY_HAND", "直插或大封装贴片，普通电烙铁即可轻松手焊"
    if des.startswith(("R", "C", "L")) and ("0603" in comp.device_name.upper() or "0603" in comp.value.upper()):
        return "MODERATE_HAND", "0603 阻容体积极小易弹飞，建议多备 50% 余量或走基础库 SMT"
    return "MODERATE_HAND", "通用贴片/插件，焊接前请核对 1 脚与极性方向"


def _compute_spare_qty(base_qty: int, solder_mode: str, fp: str, des_list: list[str], spare_mode: str) -> int:
    if spare_mode == "standard":
        return 1 if solder_mode == "MODERATE_HAND" and any(d[0] in ("R", "C") for d in des_list) else 0

    fp_u = fp.upper()
    is_passive = any(d[0] in ("R", "C", "L") for d in des_list if d)
    if is_passive or any(k in fp_u for k in ("0402", "0603", "0805", "1206")):
        return max(5, math.ceil(base_qty * 0.5))
    if any(k in fp_u for k in ("SOT-", "SOD-", "LED", "MSK-")) or any(d.startswith(("D", "Q", "SW")) for d in des_list):
        return max(2, math.ceil(base_qty * 0.3))
    return 0


def _detect_accessories(snap: ProjectSnapshot, boards: int) -> list[MechanicalAccessoryItem]:
    items: list[MechanicalAccessoryItem] = []
    seen_labels: set[str] = set()

    for comp in snap.components:
        if comp.dnp or comp.exclude_from_bom:
            continue
        des = comp.designator.upper()
        desc = f"{comp.device_name} {comp.footprint_name} {comp.value}".upper()
        if "BAT" in des or "电池" in desc:
            if "battery" not in seen_labels:
                seen_labels.add("battery")
                items.append(
                    MechanicalAccessoryItem(
                        item="3.7V 单节聚合物锂电池（带保护板 + PH2.0/2.54 端子）",
                        spec="下单前确认端子正负极线序与 PCB 丝印一致",
                        suggested_qty=boards,
                        source_hint=f"对应位号 `{comp.designator}`",
                        reason="PCB 上检测到电池供电接口，立创商城一般需单独在电商平台购入成品电池包",
                    )
                )
        if "LCD" in des or "OLED" in des or "FPC" in desc or "KF2EDGSRMG" in desc:
            if "display" not in seen_labels:
                seen_labels.add("display")
                items.append(
                    MechanicalAccessoryItem(
                        item="显示屏幕模组（下单前请再次核对接口针脚数与间距）",
                        spec=comp.footprint_name or comp.device_name,
                        suggested_qty=boards,
                        source_hint=f"对应位号 `{comp.designator}`",
                        reason="屏幕接口属于整机外接模块，购买前务必核对供电电压（3.3V/5V）和物理封装",
                    )
                )
        if "MIC" in des or "AMP" in des or "SPK" in des:
            if "audio" not in seen_labels:
                seen_labels.add("audio")
                items.append(
                    MechanicalAccessoryItem(
                        item="音频模块 / 微型扬声器（4Ω 或 8Ω 腔体喇叭 + I2S 麦克风模块）",
                        spec=comp.footprint_name or comp.device_name,
                        suggested_qty=boards,
                        source_hint=f"对应位号 `{comp.designator}`",
                        reason="检测到音频扩展排针，需搭配对应扬声器/麦克风成品模组使用",
                    )
                )
        if "ESP32" in desc or "STM32" in desc or "CON2.0MM" in desc:
            if "mcu_mod" not in seen_labels:
                seen_labels.add("mcu_mod")
                items.append(
                    MechanicalAccessoryItem(
                        item="核心开发板与配套排针/排母（防焊坏可插拔备件）",
                        spec=comp.device_name or comp.manufacturer_part,
                        suggested_qty=boards,
                        source_hint=f"对应位号 `{comp.designator}`",
                        reason="核心板建议配母座插拔安装，先独立通电测试底板电源正常后再插入主控",
                    )
                )

    mounting_holes = [h for h in snap.holes if h.kind == "NPTH_PAD"]
    if mounting_holes:
        avg_d = sum(max(h.width_mm, h.height_mm) for h in mounting_holes) / len(mounting_holes)
        screw_spec = "M3 螺丝 + M3 六角铜柱/自攻螺钉" if avg_d >= 2.8 else "M2 螺丝 + M2 铜柱/热熔螺母"
        items.append(
            MechanicalAccessoryItem(
                item=f"3D 外壳紧固螺丝套装（{screw_spec}）",
                spec=f"孔径约 {avg_d:.1f}mm，建议配 6mm–10mm 长度规格",
                suggested_qty=max(4, len(mounting_holes) * boards * 2),
                source_hint=f"PCB 共检测到 {len(mounting_holes)} 个非金属化孔",
                reason="用于将 PCB 锁紧在自动生成的 3D 打印外壳定位柱上",
            )
        )

    return items


def _analyze_pcb_order(snap: ProjectSnapshot) -> PcbOrderParams:
    if snap.board_bbox_mm:
        min_x, min_y, max_x, max_y = snap.board_bbox_mm
        w = round(max_x - min_x, 2)
        h = round(max_y - min_y, 2)
    else:
        w, h = 0.0, 0.0

    # 统计使用中的铜层数量
    copper_lids = [lid for lid, info in snap.layers.items() if info.use and (lid in (1, 2) or 15 <= lid <= 46)]
    layers_count = len(copper_lids) or 2

    min_track = min((t.width_mm for t in snap.tracks), default=None)
    min_via_hole = min((v.hole_mm for v in snap.vias if v.hole_mm > 0), default=None)
    min_via_dia = min((v.diameter_mm for v in snap.vias if v.diameter_mm > 0), default=None)

    jlc_eval = evaluate_jlc_free_envelope(
        w if w > 0 else None,
        h if h > 0 else None,
        layers_count,
    )
    within_100 = bool(jlc_eval.get("within_100x100_and_ge_10mm", False))
    notes: list[str] = []
    if within_100:
        notes.append(f"当前尺寸 {w} x {h} mm 在 10–100 mm 区间内，符合嘉立创常规小板打样几何尺寸窗口（实际免费资格以下单页为准）。")
    else:
        disq = "; ".join(jlc_eval.get("disqualifiers") or [])
        notes.append(f"当前尺寸 {w} x {h} mm 不满足常规免费打样尺寸/层数边界（{disq or '需按实际面积与工艺规则计费'}）。")

    if min_via_hole is not None and min_via_hole < 0.3:
        notes.append(f"检测到最小过孔内径 {min_via_hole:.2f} mm < 0.30 mm，请确认是否触发最小孔径加价或免费过孔规则。")
    if layers_count > 2:
        notes.append(f"检测到内电/中间信号层（共 {layers_count} 层铜），可选沉金工艺（ENIG），建议 0.3mm 以上过孔盖油（Tented）。")
    else:
        notes.append("标准 2 层板新手推荐『有铅喷锡（熔点低更好上锡）』或『沉金（焊盘更平整）』。")

    return PcbOrderParams(
        width_mm=w,
        height_mm=h,
        copper_layers=layers_count,
        min_track_mm=round(min_track, 3) if min_track is not None else None,
        min_via_hole_mm=round(min_via_hole, 3) if min_via_hole is not None else None,
        min_via_dia_mm=round(min_via_dia, 3) if min_via_dia is not None else None,
        within_100x100=within_100,
        recommended_thickness_mm="1.6 mm（默认通用强度，与 3D 外壳卡槽匹配）",
        surface_finish_advice="沉金 ENIG（平整防氧化）" if layers_count > 2 else "有铅喷锡（手焊新手最友好）或沉金",
        via_covering_advice="过孔盖油（防止手焊时连锡短路）",
        notes=notes,
    )


def generate_bom_pack(
    project_dir: str | Path,
    out_dir: str | Path,
    *,
    boards: int = 1,
    spare_mode: str = "beginner",
    journey_path: str | Path | None = None,
    force_overwrite: bool = False,
) -> BomPackResult:
    """Generate LCSC procurement CSV, layperson shopping guide, and JLCEDA PCB ordering card."""
    if boards < 1:
        raise ValueError("boards 必须 >= 1")
    if spare_mode not in ALLOWED_SPARE_MODES:
        raise ValueError(f"不支持的 spare_mode={spare_mode}，可选：{ALLOWED_SPARE_MODES}")

    src = Path(project_dir).resolve()
    dst = ensure_safe_output_dir(out_dir)
    if src == dst or dst.is_relative_to(src) or src.is_relative_to(dst):
        raise ValueError(f"out_dir ({dst}) 与原工程目录 ({src}) 不得重叠，禁止写入原工程内部")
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
                f"当前工程指纹 ({snap.project_tree_sha256[:12]}) 与 S4 已确认指纹 ({str(s4_row['source_sha256'])[:12]}) 不一致；请重新通过 S4 门禁并确认后再生成采购包"
            )
        elif s4_row and s4_row.get("approval_status") == "pending_confirmation":
            raise ValueError("S4 门禁处于待重新确认状态 (pending_confirmation)，请先重新通过 S4 门禁并确认后再生成采购包")
    active_comps = [c for c in snap.components if not c.dnp and not c.exclude_from_bom]
    dnp_comps = [c for c in snap.components if c.dnp or c.exclude_from_bom]

    # 聚合相同物料行
    grouped: dict[tuple[str, str, str, str], list[ComponentInfo]] = {}
    for c in active_comps:
        key = (
            (c.supplier_part or "").strip(),
            (c.manufacturer_part or c.device_name or "").strip(),
            (c.value or "").strip(),
            (c.footprint_name or "").strip(),
        )
        grouped.setdefault(key, []).append(c)

    line_items: list[BomLineItem] = []
    missing_lcsc_count = 0
    for idx, ((sp, mpn, val, fp), comps) in enumerate(
        sorted(grouped.items(), key=lambda kv: (kv[0][0] == "", kv[1][0].designator)),
        1,
    ):
        des_list = sorted(c.designator for c in comps)
        solder_mode, solder_note = classify_solder_difficulty(comps[0])
        unit_qty = len(comps)
        base_qty = unit_qty * boards
        spare_qty = _compute_spare_qty(base_qty, solder_mode, fp, des_list, spare_mode)
        order_qty = base_qty + spare_qty
        is_missing = not sp or sp.upper() in ("TBD", "NONE", "N/A")
        if is_missing:
            missing_lcsc_count += 1
            lib_hint = "缺立创编号(需手搜/用 bom_map 补齐)"
        else:
            lib_hint = "可直接在立创商城按 C 编号搜购"

        line_items.append(
            BomLineItem(
                item_no=idx,
                designators=des_list,
                supplier_part=sp or "MISSING",
                manufacturer_part=mpn or "-",
                value=val or "-",
                footprint=fp or "-",
                unit_qty=unit_qty,
                boards=boards,
                base_qty=base_qty,
                spare_qty=spare_qty,
                order_qty=order_qty,
                solder_mode=solder_mode,
                library_hint=lib_hint,
                note=solder_note,
            )
        )

    accessories = _detect_accessories(snap, boards)
    pcb_order = _analyze_pcb_order(snap)

    marker_file = dst / GATEPILOT_MARKER
    csv_file = dst / "lcsc_bom.csv"
    shop_file = dst / "shopping_list.md"
    order_file = dst / "pcb_order_card.md"
    manifest_file = dst / "bom_pack_manifest.json"
    ensure_writable_artifacts(marker_file, csv_file, shop_file, order_file, manifest_file)
    dst.mkdir(parents=True, exist_ok=True)
    marker_file.write_text("LCEDA-GatePilot workspace\n", encoding="utf-8")

    # 1. lcsc_bom.csv (UTF-8-SIG 便于 Excel 直接打开与立创 BOM 上传)
    with csv_file.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "序号",
                "立创编号(Supplier Part)",
                "原厂型号/器件(Manufacturer Part)",
                "规格参数(Value)",
                "封装(Footprint)",
                "单板用量",
                "备件余量",
                "建议采购总数",
                "位号(Designator)",
                "焊接友好度",
                "采购/焊接提示",
            ]
        )
        for it in line_items:
            writer.writerow(
                [
                    it.item_no,
                    it.supplier_part,
                    it.manufacturer_part,
                    it.value,
                    it.footprint,
                    it.base_qty,
                    it.spare_qty,
                    it.order_qty,
                    ",".join(it.designators),
                    it.solder_mode,
                    it.note,
                ]
            )

    # 2. shopping_list.md
    shop_lines: list[str] = [
        f"# {snap.project_name} — 分渠道物料采购清单（S5）",
        "",
        f"- **生成工具**：`LCEDA-GatePilot v{__version__}`",
        f"- **工程指纹 SHA-256**：`{snap.project_tree_sha256}`",
        f"- **按制作套数**：`{boards}` 套 | **备件策略**：`{spare_mode}`（小封装阻容自动加防弹飞备件）",
        f"- **元器件概览**：应焊 {len(active_comps)} 颗（聚合 {len(line_items)} 行 BOM），缺失 C 料号 **{missing_lcsc_count}** 项，DNP 暂不焊 {len(dnp_comps)} 颗",
        "",
        "## 一、立创商城电子元器件清单（可直接导入 `lcsc_bom.csv`）",
        "",
        "| 序号 | 立创编号 | 器件型号 / 值 | 封装 | 单板 | 总需 | 备件 | **下单数** | 位号 | 焊接方式建议 |",
        "| :---: | :---: | :--- | :--- | :---: | :---: | :---: | :---: | :--- | :--- |",
    ]
    for it in line_items:
        shop_lines.append(
            f"| {it.item_no} | `{it.supplier_part}` | `{it.manufacturer_part}` ({it.value}) | `{it.footprint}` | {it.unit_qty} | {it.base_qty} | +{it.spare_qty} | **{it.order_qty}** | {', '.join(it.designators)} | `{it.solder_mode}` |"
        )
    shop_lines.extend(
        [
            "",
            "> 注：同目录随附的 11 列 `lcsc_bom.csv` 为兼容既往 M6 自动化脚本与立创导入格式保持固定表头，当 `--boards > 1` 时其 `单板用量` 列实际写入的是按套总需基础量 `base_qty`；单板基准用量请以上表 `单板` 列为准。",
            "",
        ]
    )

    if missing_lcsc_count > 0:
        shop_lines.append("> ⚠️ **待补料号提示**：上表中标记为 `MISSING` 的器件尚未绑定立创 `C` 编号，下单前可在嘉立创商城确认替换或用 `gatepilot fix --bom-map` 补全。")
        shop_lines.append("")

    shop_lines.extend(["## 二、非电子件 / 外接模组 / 结构紧固件清单（淘宝/立创模块区同步购买）", ""])
    if accessories:
        shop_lines.extend(
            [
                "| 配件名称 | 建议规格 | 建议数量 | 关联位置 | 原因说明 |",
                "| :--- | :--- | :---: | :--- | :--- |",
            ]
        )
        for acc in accessories:
            shop_lines.append(f"| {acc.item} | {acc.spec} | {acc.suggested_qty} | {acc.source_hint} | {acc.reason} |")
    else:
        shop_lines.append("- 本板暂未检测到电池/屏幕/安装孔等额外结构模组。")
    shop_lines.append("")

    has_battery_acc = any("锂电池" in a.item or "电池" in a.item for a in accessories)
    safety_lines = [
        "## 三、新手一次点亮必备工具与安全自检",
        "",
        "- [ ] 恒温电烙铁（尖头 + 刀头）及 **低温含铅焊锡丝（63/37，或改用无铅 SAC305 锡丝，温度高约 30°C）**",
        "- [ ] **安全与防护（必读）**：焊接务必开启抽风/开窗通风，使用含铅焊锡后须洗手；切勿边焊边进食",
        "- [ ] **助焊膏/松香笔** + **吸锡带**（焊接 SOIC/Type-C/SOT-23 防连锡）",
        "- [ ] **弯头防静电镊子** + **数字万用表**（通断蜂鸣档 + 直流电压档，上电前必测短路！）",
        "- [ ] 75%–99% 异丙醇/洗板水 + 棉签（**易燃液体**：远离热风枪与明火，焊板完全冷却后再擦洗）",
    ]
    if has_battery_acc:
        safety_lines.append("- [ ] **锂电池安全**：接线前务必用万用表二次核对 `BAT+`/`BAT-` 极性；防刺破鼓包，裸板测试期勿放在导电金属桌面")
    safety_lines.append("")
    shop_lines.extend(safety_lines)
    shop_file.write_text("\n".join(shop_lines), encoding="utf-8")

    # 3. pcb_order_card.md
    jlc_env = evaluate_jlc_free_envelope(pcb_order.width_mm, pcb_order.height_mm, pcb_order.copper_layers)
    size_status = "合规" if jlc_env["within_100x100_and_ge_10mm"] else "超限 (ESTIMATE 按面积计价)"
    layer_status = "合规（1–4 层规则适用，具体可选色以当期领券页为准）" if jlc_env["within_1_to_4_layers"] else "超限（6 层需核对当期专属券或按常规计费）"
    order_lines: list[str] = [
        f"# {snap.project_name} — 嘉立创 PCB 打样参数抄写卡（S5）",
        "",
        "照着下面每一栏在 **嘉立创下单助手 / 网页端** 选择即可，不用担心选错导致装不进外壳或焊不了：",
        "",
        "| 下单参数项 | 本工程推荐填写值 | 工程提取依据 / 解释 |",
        "| :--- | :--- | :--- |",
        f"| **板子尺寸（长 x 宽）** | **`{pcb_order.width_mm:.2f} mm x {pcb_order.height_mm:.2f} mm`** | 自动解析自 `.epcb2` 真实板框（`{'满足 10x10cm 优惠尺寸' if pcb_order.within_100x100 else '超出 10x10cm 按面积计价'}`） |",
        f"| **板子层数** | **`{pcb_order.copper_layers} 层板`** | 从 `.epcb2` `LAYER` 表动态检测到使用中铜层 |",
        f"| **板子厚度** | **`{pcb_order.recommended_thickness_mm}`** | 与配套 3D 外壳装配卡槽参数同步锁定 |",
        f"| **表面处理工艺** | **`{pcb_order.surface_finish_advice}`** | 兼顾焊盘平整度与手工焊接难度 |",
        f"| **过孔处理方式** | **`{pcb_order.via_covering_advice}`** | 防止手工拖焊或镊子误触造成过孔短路 |",
        f"| **最小线宽 / 最小过孔** | 线宽 `{pcb_order.min_track_mm or '-'} mm` / 孔径 `{pcb_order.min_via_hole_mm or '-'} mm` | 自动扫描全板所有走线与过孔的最小值 |",
        "| **确认生产稿** | 强烈建议勾选 **需要确认生产稿** | 下单后可再用本工具/人工核对板框、安装孔和正反丝印 |",
        "",
        f"## 嘉立创免费打样券合规核验（{JLC_POLICY_SNAPSHOT}，仅核对，严禁自动下单或付款）",
        "",
        "| 核验项 | 当前工程状态 | 规则约束与人工确认要点 |",
        "| :--- | :--- | :--- |",
        f"| **尺寸边界 (`10–100 mm`)** | `{size_status}` | 长宽均须落在 `10.00–100.00 mm` |",
        f"| **层数边界 (`1–4 层`)** | `{layer_status}` | 详见下方由统一规则模块 (`jlc_rules`) 生成的政策细则 |",
        "| **价格与库存属性** | `ESTIMATE` | 未在登录网页实时读价前，任何费用/库存估算均标为 `ESTIMATE`，由您人工确认并完成支付 |",
        "",
        "### 免费券细则与人工复核清单（来源：`jlc_rules`）",
        "",
        *[f"- {rule_item}" for rule_item in jlc_env.get("process_checklist", [])],
        *([f"- ⚠️ **阻断/提示**：{dq}" for dq in jlc_env.get("disqualifiers", [])] if jlc_env.get("disqualifiers") else []),
        "",
        "## 下单核对注意事项",
        "",
        *[f"- {n}" for n in pcb_order.notes],
        "",
    ]
    order_file.write_text("\n".join(order_lines), encoding="utf-8")

    res = BomPackResult(
        project_name=snap.project_name,
        project_tree_sha256=snap.project_tree_sha256,
        boards=boards,
        spare_mode=spare_mode,
        out_dir=dst.as_posix(),
        csv_path=csv_file.as_posix(),
        shopping_list_path=shop_file.as_posix(),
        pcb_order_card_path=order_file.as_posix(),
        manifest_path=manifest_file.as_posix(),
        total_active_components=len(active_comps),
        unique_bom_lines=len(line_items),
        missing_lcsc_count=missing_lcsc_count,
        dnp_count=len(dnp_comps),
        line_items=line_items,
        accessories=accessories,
        pcb_order=pcb_order,
    )
    manifest_file.write_text(json.dumps(res.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    if jp is not None:
        update_journey_stage(
            jp,
            "S5",
            "completed",
            artifacts=[csv_file.as_posix(), shop_file.as_posix(), order_file.as_posix()],
            summary=f"已生成 {len(line_items)} 行立创 BOM ({boards} 套/{spare_mode} 备件) 与打样参数卡（待用户逐项人工核对后手工下单）",
            approval_status="pending_confirmation",
            source_sha256=snap.project_tree_sha256,
        )
    return res
