"""Zero-drift MCU firmware pin header & 100%-BOM staged soldering checklist generator."""

from __future__ import annotations

import importlib.resources as pkg_resources
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import __version__
from .autofix import GATEPILOT_MARKER
from .models import ComponentInfo, ProjectSnapshot
from .wish import ensure_safe_output_dir, ensure_writable_artifacts, find_writable_journey, update_journey_stage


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
    selftest_path: str = ""
    troubleshooting_path: str = ""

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


def _sanitize_c_comment(raw: Any) -> str:
    """Escape comment-closing/opening tokens and collapse newlines before embedding inside C /* ... */ comments."""
    txt = str(raw or "").replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    return txt.replace("*/", "* /").replace("/*", "/ *").strip()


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
        return f"GPIO_NUM_{m.group(1)}" if m else f"GPIO_NUM_NC /* pad {_sanitize_c_comment(pad_num)} */"
    if template == "stm32-hal":
        m = re.match(r"^P([A-Z])(\d+)$", g.upper())
        if m:
            return f"GPIO_PIN_{m.group(2)} /* GPIO{m.group(1)} */"
        safe_tok = re.sub(r"[^A-Za-z0-9_]+", "_", g or pad_num).strip("_") or "NC"
        return f"GPIO_PIN_{safe_tok}"
    # arduino
    if g.isdigit():
        return g
    return _c_string(g or pad_num)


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


def _c_string(text: str) -> str:
    escapes = {char: f"\\{char:03o}" for char in range(32)}
    escapes.update({ord('"'): r'\"', ord("\\"): r"\\", 127: r"\177"})
    return '"' + text.translate(escapes) + '"'


def _render_bringup_selftest(
    snap: ProjectSnapshot,
    mcu: ComponentInfo,
    template: str,
    pin_entries: list[PinMappingEntry],
) -> tuple[str, str]:
    """Generate factory bring-up self-test firmware skeleton using macros from board_pins.h."""
    active = [p for p in pin_entries if p.macro_name and p.c_pin_expr]
    adc_pins = [p for p in active if p.divider_info or "ADC" in p.net.upper() or "ADC" in p.default_fn.upper()]
    btn_pins = [
        p
        for p in active
        if any(k in p.net.upper() for k in ("KEY", "BTN", "SW"))
        or any(d.upper().startswith(("SW", "K")) for d in p.connected_devices)
    ]
    led_pins = [p for p in active if any(k in p.net.upper() for k in ("LED", "RGB", "WS2812"))]
    other_pins = [p for p in active if p not in adc_pins and p not in btn_pins and p not in led_pins]
    project_name = _c_string(snap.project_name)

    filename = "bringup_selftest.ino" if template == "arduino" else "bringup_selftest.c"
    lines: list[str] = [
        "/*",
        f" * {_sanitize_c_comment(snap.project_name)} - 出厂硬件上电自检骨架程序 (S7)",
        f" * 绑定主板指纹: {snap.project_tree_sha256} (MCU: {_sanitize_c_comment(mcu.designator)})",
        f" * 模板类型: {_sanitize_c_comment(template)}",
        " * 使用方法: 与同目录 board_pins.h 一起放入工程源码编译烧录，打开串口监视器查看自检输出。",
        " */",
        "",
        '#include "board_pins.h"',
        "#include <stdio.h>",
        "",
    ]

    if template == "esp-idf":
        lines.extend(
            [
                '#include "driver/gpio.h"',
                '#include "freertos/FreeRTOS.h"',
                '#include "freertos/task.h"',
                "",
                "static void gatepilot_log_gpio_inventory(void) {",
                f'    printf("\\n=== %s 硬件 Bring-Up 自检开始 ===\\n", {project_name});',
            ]
        )
        for p in active:
            lines.append(
                f'    printf("[PIN] {p.macro_name} -> GPIO=%d (NET=%s)\\n", (int){p.macro_name}, {_c_string(p.net)});'
            )
        lines.extend(["}", ""])

        lines.append("static void gatepilot_test_inputs_and_adc(void) {")
        for p in btn_pins:
            devices = ", ".join(p.connected_devices) or "按键"
            comment = _sanitize_c_comment(f"按键检测: {p.net} (外接 {devices})")
            lines.extend(
                [
                    f"    /* {comment} */",
                    f"    gpio_reset_pin({p.macro_name});",
                    f"    gpio_set_direction({p.macro_name}, GPIO_MODE_INPUT);",
                    f"    gpio_set_pull_mode({p.macro_name}, GPIO_PULLUP_ONLY);",
                    f'    printf("[KEY] {p.macro_name} 当前电平=%d (请手按测试是否翻转)\\n", gpio_get_level({p.macro_name}));',
                ]
            )
        for p in adc_pins:
            if p.divider_info:
                scale = float(p.divider_info["scale"])
                source_rail = _c_string(p.divider_info["source_rail"])
                adc_comment = _sanitize_c_comment(
                    f"ADC 分压采样子系统: {p.divider_info['r_top']} / {p.divider_info['r_bot']} -> 倍率 {scale:.4f}x"
                )
                lines.extend(
                    [
                        f"    /* {adc_comment} */",
                        f"    const float {p.macro_name}_SCALE = {scale:.4f}f;",
                        f'    printf("[ADC] {p.macro_name} 实板分压还原系数=%.4f (源电源轨=%s)\\n", {p.macro_name}_SCALE, {source_rail});',
                    ]
                )
            else:
                lines.append(f'    printf("[ADC] {p.macro_name} 已就绪 (请接标准电压验证采样)\\n");')
        for p in led_pins:
            lines.extend(
                [
                    f"    gpio_reset_pin({p.macro_name});",
                    f"    gpio_set_direction({p.macro_name}, GPIO_MODE_OUTPUT);",
                    f"    gpio_set_level({p.macro_name}, 1);",
                    f'    printf("[LED] {p.macro_name} 已拉高，请确认板载灯亮起\\n");',
                ]
            )
        for p in other_pins[:8]:
            comment = _sanitize_c_comment(f"待外设联调引脚: {p.macro_name} ({p.net}) -> {p.c_pin_expr}")
            lines.append(f"    /* {comment} */")
        lines.extend(
            [
                "}",
                "",
                "void gatepilot_bringup_selftest_run(void) {",
                "    gatepilot_log_gpio_inventory();",
                "    gatepilot_test_inputs_and_adc();",
                '    printf("=== Bring-Up 基础诊断完成，请逐项确认串口回显 ===\\n");',
                "}",
                "",
            ]
        )
    elif template == "arduino":
        lines.extend(
            [
                "#include <Arduino.h>",
                "",
                "void setup() {",
                "    Serial.begin(115200);",
                "    delay(300);",
                f'    Serial.println({_c_string(f"=== {snap.project_name} Arduino Bring-Up Selftest ===")});',
            ]
        )
        for p in btn_pins:
            lines.append(f"    pinMode({p.macro_name}, INPUT_PULLUP);")
        for p in led_pins:
            lines.append(f"    pinMode({p.macro_name}, OUTPUT);")
        for p in adc_pins:
            if p.divider_info:
                scale = float(p.divider_info["scale"])
                lines.append(f'    Serial.print("[ADC] {p.macro_name} scale="); Serial.println({scale:.4f}f, 4);')
        lines.extend(["}", "", "void loop() {"])
        for p in btn_pins:
            lines.append(f'    Serial.print("{p.macro_name}="); Serial.print(digitalRead({p.macro_name})); Serial.print(" ");')
        lines.extend(
            [
                '    Serial.println("");',
                "    delay(500);",
                "}",
                "",
            ]
        )
    else:  # stm32-hal
        lines.extend(
            [
                "void gatepilot_bringup_selftest_run(void) {",
                f'    printf("=== %s STM32 Bring-Up Selftest ===\\n", {project_name});',
            ]
        )
        for p in active:
            lines.append(
                f'    printf("[PIN] {p.macro_name} -> %u (NET=%s)\\n", (unsigned){p.macro_name}, {_c_string(p.net)});'
            )
        for p in adc_pins:
            if p.divider_info:
                scale = float(p.divider_info["scale"])
                lines.append(f'    printf("[ADC] {p.macro_name} 实板分压还原倍率=%.4f\\n", {scale:.4f}f);')
        lines.extend(["}", ""])

    return filename, "\n".join(lines)


def _guess_expected_rail_voltage(rail: str) -> tuple[str, str]:
    u = rail.upper()
    if any(k in u for k in ("5V", "VBUS", "USB")):
        return "4.75 V ~ 5.25 V（USB 正常区间）", "未接稳压前先测对 GND 阻值应 > 100 Ω"
    if any(k in u for k in ("VBAT", "VSYS", "BATT")):
        return "3.50 V ~ 4.25 V（单节锂电池区间）", "确认正负极切勿反接"
    if any(k in u for k in ("3V3", "3.3", "3V0", "3.0")):
        return "2.95 V ~ 3.38 V（依据实际 LDO 型号为 3.0V 或 3.3V）", "先不插主控模块，实测空载稳压合格再装主控"
    return "按原理图设计值实测核对", "断电状态下对 GND 二极管档不应直接蜂鸣短路"


def _render_troubleshooting_guide(
    snap: ProjectSnapshot,
    mcu: ComponentInfo,
    mcu_part: str,
    power_rails: list[str],
    pin_entries: list[PinMappingEntry],
    dnp_list: list[ComponentInfo],
) -> str:
    lines: list[str] = [
        f"# {snap.project_name} — 万用表分段排查与整机总装指南（S8）",
        "",
        f"- **工程指纹 SHA-256**：`{snap.project_tree_sha256}`",
        f"- **主控基准**：`{mcu.designator}` (`{mcu_part}`)",
        f"- **暂不焊接件（DNP）**：{', '.join(c.designator for c in dnp_list) or '无'}",
        "",
        "## 一、上电前断电自检与实测电压对照表（新手保命关卡）",
        "",
        "> 每次焊完一个阶段或准备插电脑前，先用数字万用表打到 **通断蜂鸣档 / 二极管档**，红表笔接 `GND`，黑表笔点下方电源轨；若长鸣不止，**绝对不要通电**！",
        "",
        "| 电源轨网络 | 工程参考电压范围 | 断电自检与测点前置条件 | 实测记录 |",
        "| :--- | :--- | :--- | :---: |",
    ]
    for rail in (power_rails or ["VCC"]):
        v_rng, pre = _guess_expected_rail_voltage(rail)
        lines.append(f"| `{rail}` | {v_rng} | {pre} | `[   ] V` |")
    lines.append("")

    div_entries = [p for p in pin_entries if p.divider_info]
    if div_entries:
        lines.extend(["## 二、实板分压与关键模拟量校准基准（基于网表确定计算）", ""])
        for p in div_entries:
            d = p.divider_info or {}
            lines.append(
                f"- **`{p.macro_name}` (`{p.net}`)**: 由 `{d.get('source_rail')}` 经 `{d.get('r_top')}`（上臂）与 `{d.get('r_bot')}`（下臂到 GND）分压，理论倍率 **`{float(d.get('scale', 1.0)):.4f}x`**；若固件测得电压明显偏离，先查这两颗电阻是否焊错阻值或虚焊。"
            )
        lines.append("")

    lines.extend(
        [
            "## 三、五大常见故障排查决策树（小白按顺序照做即可）",
            "",
            "1. **故障现象 A：刚插上 USB / 电池就发烫、冒烟或电源灯不亮**",
            "   - **立刻断电**！检查 `Type-C` 引脚、`SOT-23-5` LDO、贴片电容有没有焊锡连桥；重点查电解/钽电容、二极管、电池座是否**正反极接反**。",
            "2. **故障现象 B：5V 输入正常，但 `3V3` / `ESP_3V3` 电源轨测不到电压**",
            "   - 确认电源总拨动开关（如有 `SW*`）是否拨到 ON；检查 LDO 的 `EN` 使能脚电压是否被拉高；复查 LDO 各焊盘是否存在假焊悬空。",
            "3. **故障现象 C：电压都正常，但插电脑不认串口 / 烧录报错**",
            "   - 确认使用的是**带数据线的 Type-C 线**（很多充电线只有供电没有 D+/D-）；按住 BOOT 键再短按 RST/上电重试进下载模式。",
            "4. **故障现象 D：能烧录但外设（屏幕/按键/语音）没反应**",
            "   - 运行 S7 生成的 `bringup_selftest` 观察串口回显；对照 `board_pins.h` 用万用表确认模块排针的供电电压与虚焊情况。",
            "5. **故障现象 E：板子功能正常，但装进 3D 外壳合不拢**",
            "   - 核对插件引脚背面剪脚是否过长顶到底壳，或检查下单时的 PCB 板厚是否与 `enclosure.scad` 中的 `pcb_t = 1.60` 一致。",
            "",
            "## 四、整机总装最终验收清单（S8 完工签核）",
            "",
            "- [ ] 电源空载与满载连续工作 5 分钟无异常发热器件",
            "- [ ] 串口自检 `bringup_selftest` 所有已接入按键/ADC/外设均输出预期数值",
            "- [ ] 清洗残留助焊剂后装入 3D 外壳，按键按压清脆回弹、充电口/拾音孔对齐不卡壳",
            "",
        ]
    )
    return "\n".join(lines)


def generate_handoff(
    project_dir: str | Path,
    out_dir: str | Path,
    snap: ProjectSnapshot | None = None,
    mcu_designator: str | None = None,
    template: str = "esp-idf",
    macro_prefix: str = "BOARD",
    include_bringup_kit: bool = True,
    journey_path: str | Path | None = None,
    force_overwrite: bool = False,
) -> HandoffResult:
    from .eprj3_parser import parse_eprj3_project

    if template not in ALLOWED_TEMPLATES:
        raise ValueError(f"不支持的固件模板 {template}，可选：{ALLOWED_TEMPLATES}")

    proj_path = Path(project_dir).resolve()
    out_path = ensure_safe_output_dir(out_dir)
    if out_path == proj_path or out_path.is_relative_to(proj_path) or proj_path.is_relative_to(out_path):
        raise ValueError(f"安全限制：handoff 输出目录 ({out_path}) 不得与原工程目录 ({proj_path}) 重叠或包含")
    if out_path.exists() and any(out_path.iterdir()) and not (out_path / GATEPILOT_MARKER).is_file() and not force_overwrite:
        raise ValueError(f"目标输出目录 {out_path} 非空且非 GatePilot 产物目录；请换新目录或启用 --force-overwrite")

    jp = find_writable_journey(Path(journey_path) if journey_path else out_path.parent / "project_journey.json", proj_path)
    if snap is None:
        snap = parse_eprj3_project(proj_path)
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
                f"当前工程指纹 ({snap.project_tree_sha256[:12]}) 与 S4 已确认指纹 ({str(s4_row['source_sha256'])[:12]}) 不一致；请先重新通过 S4 门禁并确认后再生成交接套件"
            )
        elif s4_row and s4_row.get("approval_status") == "pending_confirmation":
            raise ValueError("S4 门禁处于待重新确认状态 (pending_confirmation)，请先重新通过 S4 门禁并确认后再生成交接套件")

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
        f" * Auto-generated by LCEDA-GatePilot v{__version__} (template: {_sanitize_c_comment(template)})",
        f" * Source Project : {_sanitize_c_comment(snap.project_name)}",
        f" * Source Tree SHA: {snap.project_tree_sha256}",
        f" * PCB Max Ticket : {snap.max_ticket_pcb}",
        f" * Target MCU     : {_sanitize_c_comment(mcu.designator)} ({_sanitize_c_comment(mcu_part)})",
        f" * Matched Profile: {_sanitize_c_comment((profile or {}).get('id') or 'GENERIC_PAD_NET')}",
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
        comment_parts = [f"Pad {_sanitize_c_comment(mcu.designator)}.{_sanitize_c_comment(entry.pad_num)} -> Net {_sanitize_c_comment(entry.net)}"]
        if entry.pull_ups:
            comment_parts.append(f"PU:{_sanitize_c_comment(','.join(entry.pull_ups))}")
        if entry.pull_downs:
            comment_parts.append(f"PD:{_sanitize_c_comment(','.join(entry.pull_downs))}")
        if entry.series_resistors:
            comment_parts.append(f"Series:{_sanitize_c_comment(','.join(entry.series_resistors))}")
        if entry.divider_info:
            d = entry.divider_info
            comment_parts.append(
                _sanitize_c_comment(f"Divider:{d['source_rail']}->{d['r_top']}/{d['r_bot']} (scale={d['scale']})")
            )
            extra_macros.append(
                f"#define {_sanitize_c_ident(entry.net + '_DIV_NUM', prefix=macro_prefix)} {d['scale']}f  /* {_sanitize_c_comment(d['r_top'])} / {_sanitize_c_comment(d['r_bot'])} */"
            )
        if entry.notes:
            comment_parts.extend(_sanitize_c_comment(n) for n in entry.notes)
        h_lines.append(f"#define {entry.macro_name:<32} {entry.c_pin_expr:<16} /* {' | '.join(comment_parts)} */")

    if extra_macros:
        h_lines.extend(["", "/* --- Detected Resistor Divider Calibration Constants --- */", *extra_macros])

    power_refs = [e for e in pin_entries if not e.macro_name]
    if power_refs:
        h_lines.extend(["", "/* Non-GPIO / Power / Unconnected Pins Reference:"])
        for e in power_refs:
            note_tail = f" - {_sanitize_c_comment(e.notes[0])}" if e.notes else ""
            h_lines.append(
                f" *   {_sanitize_c_comment(mcu.designator)}.{_sanitize_c_comment(e.pad_num)}: {_sanitize_c_comment(e.net)} ({_sanitize_c_comment(e.role)}{note_tail})"
            )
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

    marker_file = out_path / GATEPILOT_MARKER
    header_file = out_path / "board_pins.h"
    checklist_file = out_path / "soldering_checklist.md"
    manifest_file = out_path / "handoff_manifest.json"
    kit_files = ()
    if include_bringup_kit:
        st_name, st_code = _render_bringup_selftest(snap, mcu, template, pin_entries)
        kit_files = (out_path / st_name, out_path / "troubleshooting_guide.md")
    ensure_writable_artifacts(marker_file, header_file, checklist_file, manifest_file, *kit_files)
    out_path.mkdir(parents=True, exist_ok=True)
    marker_file.write_text("LCEDA-GatePilot workspace\n", encoding="utf-8")

    header_file.write_text("\n".join(h_lines), encoding="utf-8")
    checklist_file.write_text("\n".join(md_lines), encoding="utf-8")

    selftest_path_str = ""
    troubleshooting_path_str = ""
    if kit_files:
        st_file, ts_file = kit_files
        st_file.write_text(st_code, encoding="utf-8")
        selftest_path_str = st_file.as_posix()

        ts_file.write_text(
            _render_troubleshooting_guide(snap, mcu, mcu_part, power_rails, pin_entries, dnp_list),
            encoding="utf-8",
        )
        troubleshooting_path_str = ts_file.as_posix()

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
        selftest_path=selftest_path_str,
        troubleshooting_path=troubleshooting_path_str,
    )
    manifest_file.write_text(json.dumps(res.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    if jp is not None:
        firmware_artifacts = [header_file.as_posix()]
        assembly_artifacts = [checklist_file.as_posix()]
        if selftest_path_str:
            firmware_artifacts.append(selftest_path_str)
        if troubleshooting_path_str:
            assembly_artifacts.append(troubleshooting_path_str)
        update_journey_stage(
            jp,
            "S7",
            "completed",
            artifacts=firmware_artifacts,
            summary="已生成零漂移头文件与自检骨架" if include_bringup_kit else "已生成零漂移头文件",
            approval_status="not_required",
            source_sha256=snap.project_tree_sha256,
        )
        update_journey_stage(
            jp,
            "S8",
            "completed",
            artifacts=assembly_artifacts,
            summary="已生成 100% 器件分步焊接表与排查指南（待用户完成阶段通电前万用表防短路确认）"
            if include_bringup_kit
            else "已生成 100% 器件分步焊接表（待用户完成阶段通电前万用表防短路确认）",
            approval_status="pending_confirmation",
            source_sha256=snap.project_tree_sha256,
        )

    return res
