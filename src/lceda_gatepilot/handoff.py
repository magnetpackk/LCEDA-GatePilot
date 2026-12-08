"""Zero-drift MCU firmware pin header & 100%-BOM staged soldering checklist generator."""

from __future__ import annotations

import importlib.resources as pkg_resources
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import __version__
from .models import ComponentInfo, ProjectSnapshot


ALLOWED_TEMPLATES = ("esp-idf", "stm32-hal", "arduino")


@dataclass
class PinMappingEntry:
    pad_num: str
    gpio: str
    role: str
    default_fn: str
    net: str
    macro_name: str
    c_pin_expr: str
    pull_ups: list[str] = field(default_factory=list)
    pull_downs: list[str] = field(default_factory=list)
    series_resistors: list[str] = field(default_factory=list)
    filter_caps: list[str] = field(default_factory=list)
    divider_info: dict[str, Any] | None = None
    connected_devices: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class HandoffResult:
    project_name: str
    project_tree_sha256: str
    max_ticket_pcb: int
    mcu_designator: str
    mcu_part: str
    matched_profile_id: str | None
    template: str
    macro_prefix: str
    header_path: str
    checklist_path: str
    manifest_path: str
    total_pcb_components: int
    dnp_components: list[str]
    checklist_covered_components: int
    checklist_coverage_pct: float
    sch_pcb_diff_warnings: list[str] = field(default_factory=list)
    power_rails: list[str] = field(default_factory=list)
    pin_mappings: list[PinMappingEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_pinmap_profiles() -> list[dict[str, Any]]:
    try:
        text = pkg_resources.files("lceda_gatepilot.data").joinpath("mcu_pinmaps.json").read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError):
        fallback = Path(__file__).resolve().parent / "data" / "mcu_pinmaps.json"
        text = fallback.read_text(encoding="utf-8")
    data = json.loads(text)
    return list(data.get("profiles") or [])


def _sanitize_c_ident(raw: str, prefix: str = "PIN") -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", raw.strip().upper()).strip("_")
    if not s:
        s = "UNNAMED"
    if s[0].isdigit():
        s = f"N_{s}"
    p = re.sub(r"[^A-Za-z0-9]+", "_", prefix.strip().upper()).strip("_") or "PIN"
    if p[0].isdigit():
        p = f"P_{p}"
    return f"{p}_{s}"


def _parse_ohms(comp: ComponentInfo) -> float | None:
    text = f"{comp.value} {comp.manufacturer_part} {comp.device_name}".upper()
    text = text.replace("KΩ", "K").replace("MΩ", "M").replace("Ω", "R").replace("OHM", "R")
    m = re.search(r"(?<![A-Z0-9.])(\d+(?:\.\d+)?)\s*(K|M|R)(?![A-Z0-9])", text)
    if not m:
        m = re.search(r"(?<![A-Z0-9.])(\d+(?:\.\d+)?)(?![A-Z0-9])", text)
        if not m:
            return None
        return float(m.group(1))
    val = float(m.group(1))
    unit = m.group(2)
    if unit == "K":
        return val * 1_000.0
    if unit == "M":
        return val * 1_000_000.0
    return val


def _format_ohms(ohms: float | None) -> str:
    if ohms is None:
        return "?"
    if ohms >= 1_000_000:
        return f"{ohms / 1_000_000:g}MΩ"
    if ohms >= 1_000:
        return f"{ohms / 1_000:g}kΩ"
    return f"{ohms:g}Ω"


def _is_gnd_net(net: str) -> bool:
    u = net.strip().upper()
    if not u:
        return False
    if u in {"GND", "VSS", "AGND", "DGND", "PGND", "SGND", "GND_ISO"}:
        return True
    return u.startswith("GND_") or u.endswith("_GND")


def _is_power_rail(net: str) -> bool:
    u = net.strip().upper()
    if not u or _is_gnd_net(u):
        return False
    for io_suffix in ("_ADC", "_SENSE", "_FB", "_PWM", "_RST", "_CS", "_MOSI", "_SCLK", "_DC", "_DIN", "_DOUT", "_BCLK", "_WS", "_SD", "_KEY", "_BTN"):
        if io_suffix in u:
            return False
    if u in {"VCC", "VDD", "VBUS", "VSYS", "VBAT", "VBAT_SW", "VIN", "VOUT", "ESP_3V3", "V_PERIPH", "3V3", "5V", "1V8", "3V0", "12V"}:
        return True
    return u.startswith(("VCC_", "VDD_", "3V3_", "5V_", "V_")) or u.endswith(("_3V3", "_5V", "_VCC", "_VDD", "_VSYS"))


def _detect_mcu(snap: ProjectSnapshot, mcu_designator: str | None, profiles: list[dict[str, Any]]) -> tuple[ComponentInfo, dict[str, Any] | None]:
    active_comps = [c for c in snap.components if not c.dnp]
    if not active_comps:
        raise ValueError("工程中无可用非 DNP 器件，无法生成 MCU 引脚映射")

    def _match_profile(comp: ComponentInfo) -> dict[str, Any] | None:
        hay = f"{comp.manufacturer_part} {comp.device_name} {comp.value}".upper()
        for prof in profiles:
            for kw in prof.get("match_keywords", []):
                if kw.upper() in hay:
                    return prof
        return None

    if mcu_designator:
        tgt = mcu_designator.strip().upper()
        for c in snap.components:
            if c.designator.upper() == tgt:
                return c, _match_profile(c)
        raise ValueError(f"未在 PCB 中找到指定 MCU 位号：{mcu_designator}")

    # 优先匹配已知 MCU Profile，再退化为引脚数最多的非连接器 IC
    for c in sorted(active_comps, key=lambda x: x.designator):
        prof = _match_profile(c)
        if prof is not None:
            return c, prof

    ics = [c for c in active_comps if c.designator.upper().startswith(("U", "IC"))]
    cands = ics or active_comps
    chosen = max(cands, key=lambda x: (len(x.pads), -ord(x.designator[0]) if x.designator else 0))
    return chosen, None


def _format_c_pin_expr(gpio: str, pad_num: str, template: str) -> str:
    g = gpio.strip()
    if template == "esp-idf":
        if g.isdigit():
            return f"GPIO_NUM_{g}"
        m = re.search(r"(\d+)$", g)
        return f"GPIO_NUM_{m.group(1)}" if m else f"GPIO_NUM_NC /* pad {pad_num} */"
    if template == "stm32-hal":
        m = re.match(r"^P([A-Z])(\d+)$", g.upper())
        if m:
            return f"GPIO_PIN_{m.group(2)} /* GPIO{m.group(1)} */"
        return f"GPIO_PIN_{g or pad_num}"
    # arduino
    if g.isdigit():
        return g
    return f"\"{g or pad_num}\""


def _analyze_net_passives(
    net: str,
    mcu_designator: str,
    comps_by_des: dict[str, ComponentInfo],
    snap: ProjectSnapshot,
) -> dict[str, Any]:
    pull_ups: list[str] = []
    pull_downs: list[str] = []
    series_resistors: list[str] = []
    filter_caps: list[str] = []
    up_candidates: list[tuple[ComponentInfo, float | None, str]] = []
    down_candidates: list[tuple[ComponentInfo, float | None]] = []
    connected_devices: set[str] = set()

    for c in snap.components:
        if c.dnp or c.designator == mcu_designator:
            continue
        pad_nets = [p.net for p in c.pads if p.net]
        if net not in pad_nets:
            continue
        des_u = c.designator.upper()
        if des_u.startswith("R") and len(c.pads) == 2:
            n0, n1 = c.pads[0].net, c.pads[1].net
            other = n1 if n0 == net else n0
            ohms = _parse_ohms(c)
            label = f"{c.designator}={_format_ohms(ohms)}"
            if _is_gnd_net(other):
                pull_downs.append(f"{label} (-> {other})")
                down_candidates.append((c, ohms))
            elif _is_power_rail(other):
                pull_ups.append(f"{label} (-> {other})")
                up_candidates.append((c, ohms, other))
            elif other and other != net:
                series_resistors.append(f"{label} (-> {other})")
                connected_devices.add(f"{c.designator}->{other}")
            continue
        if des_u.startswith("C") and len(c.pads) == 2:
            n0, n1 = c.pads[0].net, c.pads[1].net
            other = n1 if n0 == net else n0
            if _is_gnd_net(other):
                val = c.value or c.manufacturer_part or "?"
                filter_caps.append(f"{c.designator}={val}")
                continue
        connected_devices.add(f"{c.designator}({c.manufacturer_part or c.device_name or c.value or 'IC'})")

    divider_info: dict[str, Any] | None = None
    if up_candidates and down_candidates:
        r_top, r_top_ohms, src_rail = up_candidates[0]
        r_bot, r_bot_ohms = down_candidates[0]
        if r_top_ohms and r_bot_ohms and r_bot_ohms > 0:
            ratio = r_bot_ohms / (r_top_ohms + r_bot_ohms)
            scale = (r_top_ohms + r_bot_ohms) / r_bot_ohms
            divider_info = {
                "source_rail": src_rail,
                "r_top": f"{r_top.designator}({_format_ohms(r_top_ohms)})",
                "r_bot": f"{r_bot.designator}({_format_ohms(r_bot_ohms)})",
                "ratio": round(ratio, 6),
                "scale": round(scale, 6),
                "filter_caps": list(filter_caps),
            }
            # 作为分压电路而非单纯偏置上下拉展示
            pull_ups.clear()
            pull_downs.clear()

    return {
        "pull_ups": sorted(pull_ups),
        "pull_downs": sorted(pull_downs),
        "series_resistors": sorted(series_resistors),
        "filter_caps": sorted(filter_caps),
        "divider_info": divider_info,
        "connected_devices": sorted(connected_devices),
    }


def _cross_check_sch_pcb(snap: ProjectSnapshot) -> list[str]:
    warnings: list[str] = []
    if not snap.sch_components:
        warnings.append("工程中未发现 .esch2 原理图器件记录，已仅以 PCB PAD_NET 为真值生成。")
        return warnings
    pcb_set = {c.designator.upper() for c in snap.components if c.designator}
    sch_set = {s.designator.upper() for s in snap.sch_components if s.designator}
    only_pcb = sorted(pcb_set - sch_set)
    only_sch = sorted(sch_set - pcb_set)
    if only_pcb:
        warnings.append(f"以下位号仅存在于 PCB 而未在原理图快照出现：{only_pcb}")
    if only_sch:
        warnings.append(f"以下位号仅存在于原理图而未同步至 PCB：{only_sch}")
    return warnings


def _classify_soldering_stages(
    snap: ProjectSnapshot,
    mcu_designator: str,
) -> tuple[dict[int, list[ComponentInfo]], list[ComponentInfo]]:
    stages: dict[int, list[ComponentInfo]] = {1: [], 3: [], 4: [], 5: []}
    dnp_list: list[ComponentInfo] = []

    power_keywords = ("TP405", "ME6211", "AMS1117", "LDO", "BUCK", "BOOST", "PMEG", "SCHOTTKY", "FUSE", "AO340", "SS-12D", "SLIDE")

    for c in sorted(snap.components, key=lambda x: x.designator):
        if c.dnp:
            dnp_list.append(c)
            continue
        des = c.designator.upper()
        meta = f"{c.manufacturer_part} {c.device_name} {c.value}".upper()
        nets = {p.net.upper() for p in c.pads if p.net}

        if des == mcu_designator.upper():
            stages[3].append(c)
        elif des.startswith(("R", "C", "L", "Y", "X")):
            stages[3].append(c)
        elif des.startswith(("D", "Q", "F", "FB")) or "BAT" in des or any(k in meta for k in power_keywords):
            stages[1].append(c)
        elif des.startswith(("SW", "K", "BTN")) and not any(n in {"VBAT", "VBAT_SW", "VBUS"} for n in nets):
            stages[5].append(c)
        elif des.startswith(("J", "H", "P", "CON", "TP")):
            stages[5].append(c)
        elif des.startswith(("U", "IC")):
            stages[4].append(c)
        else:
            stages[4].append(c)

    # 硬不变量自校：全部非 DNP PCB 器件 100% 覆盖、无漏件无重复
    non_dnp = [c for c in snap.components if not c.dnp]
    assigned = stages[1] + stages[3] + stages[4] + stages[5]
    if len(assigned) != len(non_dnp):
        raise RuntimeError(f"分步焊接清单器件覆盖数不匹配: assigned={len(assigned)} != non_dnp={len(non_dnp)}")

    return stages, dnp_list


def generate_handoff(
    project_dir: str | Path,
    out_dir: str | Path,
    snap: ProjectSnapshot | None = None,
    mcu_designator: str | None = None,
    template: str = "esp-idf",
    macro_prefix: str = "BOARD",
) -> HandoffResult:
    from .eprj3_parser import parse_eprj3_project

    if template not in ALLOWED_TEMPLATES:
        raise ValueError(f"不支持的固件模板 {template}，可选：{ALLOWED_TEMPLATES}")

    proj_path = Path(project_dir).resolve()
    out_path = Path(out_dir).resolve()
    if out_path == proj_path or out_path.is_relative_to(proj_path) or proj_path.is_relative_to(out_path):
        raise ValueError(f"安全限制：handoff 输出目录 ({out_path}) 不得与原工程目录 ({proj_path}) 重叠或包含")

    if snap is None:
        snap = parse_eprj3_project(proj_path)

    profiles = load_pinmap_profiles()
    mcu, profile = _detect_mcu(snap, mcu_designator=mcu_designator, profiles=profiles)
    mcu_part = mcu.manufacturer_part or mcu.device_name or mcu.value or mcu.footprint_name or mcu.designator
    prof_pins: dict[str, dict[str, str]] = (profile or {}).get("pins", {})
    comps_by_des = {c.designator: c for c in snap.components}

    power_rails = sorted({n for n in snap.nets if _is_power_rail(n)})
    sch_pcb_warnings = _cross_check_sch_pcb(snap)

    # 对每个焊盘生成零漂移映射（优先按物理焊盘序号排序）
    def _pad_sort_key(p) -> tuple[int, str]:
        return (0, f"{int(p.num):06d}") if p.num.isdigit() else (1, p.num)

    pin_entries: list[PinMappingEntry] = []
    used_macros: set[str] = set()
    for pad in sorted(mcu.pads, key=_pad_sort_key):
        pinfo = prof_pins.get(pad.num, {})
        role = str(pinfo.get("role") or ("POWER" if _is_power_rail(pad.net) else "GND" if _is_gnd_net(pad.net) else "IO")).upper()
        gpio = str(pinfo.get("gpio") or "")
        default_fn = str(pinfo.get("default_fn") or "")
        notes: list[str] = []
        if pinfo.get("note"):
            notes.append(str(pinfo["note"]))

        if role != "GPIO" or not pad.net:
            pin_entries.append(
                PinMappingEntry(
                    pad_num=pad.num,
                    gpio=gpio,
                    role=role,
                    default_fn=default_fn,
                    net=pad.net or "NC",
                    macro_name="",
                    c_pin_expr="",
                    notes=notes,
                )
            )
            continue

        macro = _sanitize_c_ident(f"PIN_{pad.net}", prefix=macro_prefix)
        if macro in used_macros:
            macro = f"{macro}_P{re.sub(r'[^A-Za-z0-9]+', '_', pad.num)}"
        used_macros.add(macro)

        c_expr = _format_c_pin_expr(gpio or pad.num, pad.num, template=template)
        topo = _analyze_net_passives(pad.net, mcu.designator, comps_by_des, snap)
        pin_entries.append(
            PinMappingEntry(
                pad_num=pad.num,
                gpio=gpio or pad.num,
                role=role,
                default_fn=default_fn,
                net=pad.net,
                macro_name=macro,
                c_pin_expr=c_expr,
                pull_ups=topo["pull_ups"],
                pull_downs=topo["pull_downs"],
                series_resistors=topo["series_resistors"],
                filter_caps=topo["filter_caps"],
                divider_info=topo["divider_info"],
                connected_devices=topo["connected_devices"],
                notes=notes,
            )
        )

    # 渲染可编译 C 头文件
    guard_ident = _sanitize_c_ident(f"{snap.project_name}_PINS_H", prefix=macro_prefix)
    h_lines: list[str] = [
        "/*",
        f" * Auto-generated by LCEDA-GatePilot v{__version__} (template: {template})",
        f" * Source Project : {snap.project_name}",
        f" * Source Tree SHA: {snap.project_tree_sha256}",
        f" * PCB Max Ticket : {snap.max_ticket_pcb}",
        f" * Target MCU     : {mcu.designator} ({mcu_part})",
        f" * Matched Profile: {(profile or {}).get('id') or 'GENERIC_PAD_NET'}",
        " * Ground Truth   : PCB PAD_NET (never guessed from schematic visual labels alone)",
        " */",
        "",
        f"#ifndef {guard_ident}",
        f"#define {guard_ident}",
        "",
    ]
    if template == "esp-idf":
        h_lines.extend(['#include "driver/gpio.h"', ""])
    elif template == "stm32-hal":
        h_lines.extend(['#include "main.h"', ""])
    else:
        h_lines.extend(["#include <stdint.h>", ""])

    h_lines.extend(
        [
            "#ifdef __cplusplus",
            'extern "C" {',
            "#endif",
            "",
            f'#define {_sanitize_c_ident("SOURCE_SHA256", prefix=macro_prefix)} "{snap.project_tree_sha256}"',
            "",
            "/* --- GPIO Pin Definitions (from PCB PAD_NET) --- */",
        ]
    )

    extra_macros: list[str] = []
    for entry in pin_entries:
        if not entry.macro_name:
            continue
        comment_parts = [f"Pad {mcu.designator}.{entry.pad_num} -> Net {entry.net}"]
        if entry.pull_ups:
            comment_parts.append(f"PU:{','.join(entry.pull_ups)}")
        if entry.pull_downs:
            comment_parts.append(f"PD:{','.join(entry.pull_downs)}")
        if entry.series_resistors:
            comment_parts.append(f"Series:{','.join(entry.series_resistors)}")
        if entry.divider_info:
            d = entry.divider_info
            comment_parts.append(
                f"Divider:{d['source_rail']}->{d['r_top']}/{d['r_bot']} (scale={d['scale']})"
            )
            extra_macros.append(
                f"#define {_sanitize_c_ident(entry.net + '_DIV_NUM', prefix=macro_prefix)} {d['scale']}f  /* {d['r_top']} / {d['r_bot']} */"
            )
        if entry.notes:
            comment_parts.extend(entry.notes)
        h_lines.append(f"#define {entry.macro_name:<32} {entry.c_pin_expr:<16} /* {' | '.join(comment_parts)} */")

    if extra_macros:
        h_lines.extend(["", "/* --- Detected Resistor Divider Calibration Constants --- */", *extra_macros])

    power_refs = [e for e in pin_entries if not e.macro_name]
    if power_refs:
        h_lines.extend(["", "/* Non-GPIO / Power / Unconnected Pins Reference:"])
        for e in power_refs:
            h_lines.append(f" *   {mcu.designator}.{e.pad_num}: {e.net} ({e.role}{' - ' + e.notes[0] if e.notes else ''})")
        h_lines.append(" */")

    h_lines.extend(
        [
            "",
            "#ifdef __cplusplus",
            "}",
            "#endif",
            "",
            f"#endif /* {guard_ident} */",
            "",
        ]
    )

    # 渲染 100% BOM 分步焊接与上电验收清单
    stages, dnp_list = _classify_soldering_stages(snap, mcu.designator)
    non_dnp_count = len([c for c in snap.components if not c.dnp])
    covered_count = sum(len(v) for v in stages.values())
    coverage_pct = 100.0 if non_dnp_count == 0 else round(covered_count * 100.0 / non_dnp_count, 2)

    def _comp_table(comps: list[ComponentInfo]) -> list[str]:
        if not comps:
            return ["- （本阶段无器件）", ""]
        rows = [
            "| [ ] | 位号 | 焊接面 | 器件型号 / 值 | 封装 | 立创编号 (LCSC) | 关键提醒 |",
            "| :---: | :--- | :---: | :--- | :--- | :--- | :--- |",
        ]
        for c in comps:
            part = c.manufacturer_part or c.device_name or c.value or "-"
            note = "**BOTTOM 面贴装**；注意脚位方向" if c.side == "BOTTOM" else "-"
            rows.append(
                f"| [ ] | `{c.designator}` | {c.side} | `{part}` ({c.value or '-'}) | `{c.footprint_name or '-'}` | `{c.supplier_part or 'MISSING'}` | {note} |"
            )
        rows.append("")
        return rows

    md_lines: list[str] = [
        f"# {snap.project_name} — 分步焊接与上电 Bring-Up 清单",
        "",
        f"- **生成工具**：`LCEDA-GatePilot v{__version__}`",
        f"- **工程指纹 SHA-256**：`{snap.project_tree_sha256}` (`max_ticket_pcb={snap.max_ticket_pcb}`)",
        f"- **主控核对基准**：`{mcu.designator}` (`{mcu_part}` / Profile=`{(profile or {}).get('id') or 'GENERIC'}`)",
        f"- **BOM 覆盖率核验**：非 DNP 应焊器件 **{covered_count} / {non_dnp_count} ({coverage_pct:.1f}%)**，DNP 暂不焊 **{len(dnp_list)}** 颗",
        "",
    ]
    if sch_pcb_warnings:
        md_lines.append("## 原理图与 PCB 一致性提示")
        for w in sch_pcb_warnings:
            md_lines.append(f"- ⚠️ {w}")
        md_lines.append("")

    md_lines.extend(["## 阶段 1：电源输入、充电、开关与保护电路（先焊电源，暂勿焊 MCU 与外设）", ""])
    md_lines.extend(_comp_table(stages[1]))

    md_lines.extend(
        [
            "## 阶段 2：空载电源轨短路排查与上电电压实测（硬性关卡，实测通过再继续）",
            "",
            "| [ ] | 电源轨 | 对 GND 万用表二极管/电阻测试 | 上电空载实测 | 放行条件 |",
            "| :---: | :--- | :--- | :--- | :--- |",
        ]
    )
    for rail in (power_rails or ["VCC"]):
        md_lines.append(f"| [ ] | `{rail}` | 确认无死短路（> 50 Ω） | ____ V | 电压稳定且无异常发热 |")
    md_lines.append("")

    md_lines.extend([f"## 阶段 3：核心主控 `{mcu.designator}` 及阻容无源件（上拉 / 下拉 / 分压 / 滤波）", ""])
    md_lines.extend(_comp_table(stages[3]))

    md_lines.extend(["## 阶段 4：外设功能 IC、电平转换与底层贴片器件", ""])
    md_lines.extend(_comp_table(stages[4]))

    md_lines.extend(["## 阶段 5：侧键、FPC/排针连接器与最终全板自检", ""])
    md_lines.extend(_comp_table(stages[5]))

    if dnp_list:
        md_lines.extend(["## 暂不焊接清单（DNP / 留空占位）", ""])
        md_lines.extend(_comp_table(dnp_list))

    out_path.mkdir(parents=True, exist_ok=True)
    header_file = out_path / "board_pins.h"
    checklist_file = out_path / "soldering_checklist.md"
    manifest_file = out_path / "handoff_manifest.json"

    header_file.write_text("\n".join(h_lines), encoding="utf-8")
    checklist_file.write_text("\n".join(md_lines), encoding="utf-8")

    res = HandoffResult(
        project_name=snap.project_name,
        project_tree_sha256=snap.project_tree_sha256,
        max_ticket_pcb=snap.max_ticket_pcb,
        mcu_designator=mcu.designator,
        mcu_part=mcu_part,
        matched_profile_id=(profile or {}).get("id"),
        template=template,
        macro_prefix=macro_prefix,
        header_path=header_file.as_posix(),
        checklist_path=checklist_file.as_posix(),
        manifest_path=manifest_file.as_posix(),
        total_pcb_components=len(snap.components),
        dnp_components=[c.designator for c in dnp_list],
        checklist_covered_components=covered_count,
        checklist_coverage_pct=coverage_pct,
        sch_pcb_diff_warnings=sch_pcb_warnings,
        power_rails=power_rails,
        pin_mappings=pin_entries,
    )
    manifest_file.write_text(json.dumps(res.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return res
