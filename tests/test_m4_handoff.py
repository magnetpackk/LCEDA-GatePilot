from __future__ import annotations

import json
import re
from pathlib import Path

from lceda_gatepilot.cli import main as cli_main
from lceda_gatepilot.eprj3_parser import parse_eprj3_project
from lceda_gatepilot.handoff import generate_handoff


ZEROCARRIER_DIR = Path(__file__).resolve().parent.parent / "cases" / "case03_s31_voice_carrier_4layer"


def test_real_zerocarrier_handoff_matches_hardware_and_100pct_bom(tmp_path: Path) -> None:
    out_dir = tmp_path / "handoff_zc"
    res = generate_handoff(
        project_dir=ZEROCARRIER_DIR,
        out_dir=out_dir,
        mcu_designator="U1",
        template="esp-idf",
        macro_prefix="ZC",
    )
    assert res.matched_profile_id == "ESP32-S31-Zero"
    assert res.total_pcb_components == 46
    assert res.checklist_covered_components == 46
    assert res.checklist_coverage_pct == 100.0
    assert not res.sch_pcb_diff_warnings

    # 校验 15 个 GPIO 引脚与实板网表零漂移
    gpio_map = {p.macro_name: p for p in res.pin_mappings if p.macro_name}
    assert len(gpio_map) == 15
    assert gpio_map["ZC_PIN_I2S_DOUT"].c_pin_expr == "GPIO_NUM_58"
    assert gpio_map["ZC_PIN_LCD_RST"].c_pin_expr == "GPIO_NUM_59"
    assert gpio_map["ZC_PIN_LCD_CS"].c_pin_expr == "GPIO_NUM_50"
    assert gpio_map["ZC_PIN_VBAT_ADC"].c_pin_expr == "GPIO_NUM_49"
    assert gpio_map["ZC_PIN_PA_SD"].c_pin_expr == "GPIO_NUM_0"

    # 校验 VBAT_ADC 自动追踪到 200k / 100k -> 3.0 倍分压比，且绝对阻值不缩水
    vbat_div = gpio_map["ZC_PIN_VBAT_ADC"].divider_info
    assert vbat_div is not None
    assert vbat_div["source_rail"] == "VBAT_SW"
    assert abs(float(vbat_div["scale"]) - 3.0) < 1e-4
    assert "200kΩ" in vbat_div["r_top"]
    assert "100kΩ" in vbat_div["r_bot"]

    # 校验 C 头文件语法不变量与绝对阻值注释
    hdr = Path(res.header_path).read_text(encoding="utf-8")
    assert "R5(200kΩ) / R6(100kΩ)" in hdr
    assert "R17=10kΩ" in hdr
    assert res.project_tree_sha256 in hdr
    assert "#ifdef __cplusplus" in hdr
    assert hdr.count("#if") == hdr.count("#endif")
    defines = re.findall(r"^#define\s+([A-Za-z_][A-Za-z0-9_]*)\b", hdr, flags=re.MULTILINE)
    assert len(defines) == len(set(defines)), "不允许出现重复 C 宏定义"

    # 校验 46 个真实器件全部出现在分步焊接表中且各有归属
    md = Path(res.checklist_path).read_text(encoding="utf-8")
    snap = parse_eprj3_project(ZEROCARRIER_DIR)
    for comp in snap.components:
        assert f"`{comp.designator}`" in md


def test_handoff_templates_and_dnp_exclusion(tmp_path: Path) -> None:
    snap = parse_eprj3_project(ZEROCARRIER_DIR)
    # 人为标记 R14 为 DNP，验证不进应焊 45 颗而进入暂不焊接列表
    for c in snap.components:
        if c.designator == "R14":
            c.dnp = True
            break

    res_ard = generate_handoff(
        project_dir=ZEROCARRIER_DIR,
        out_dir=tmp_path / "handoff_ard",
        snap=snap,
        template="arduino",
        macro_prefix="ARD",
    )
    assert res_ard.dnp_components == ["R14"]
    assert res_ard.checklist_covered_components == 45
    assert res_ard.checklist_coverage_pct == 100.0
    hdr_ard = Path(res_ard.header_path).read_text(encoding="utf-8")
    assert "#include <stdint.h>" in hdr_ard
    assert "#define ARD_PIN_PA_SD                    0" in hdr_ard

    res_stm = generate_handoff(
        project_dir=ZEROCARRIER_DIR,
        out_dir=tmp_path / "handoff_stm",
        snap=snap,
        template="stm32-hal",
        macro_prefix="STM",
    )
    hdr_stm = Path(res_stm.header_path).read_text(encoding="utf-8")
    assert '#include "main.h"' in hdr_stm
    assert "GPIO_PIN_" in hdr_stm


def test_cli_handoff_blocks_write_inside_project(tmp_path: Path, capsys) -> None:
    rc_bad = cli_main(["handoff", str(ZEROCARRIER_DIR), "--out-dir", str(ZEROCARRIER_DIR / "nested_out")])
    assert rc_bad == 3
    err_json = json.loads(capsys.readouterr().out)
    assert err_json["ok"] is False

    out_ok = tmp_path / "cli_handoff"
    rc_ok = cli_main(["handoff", str(ZEROCARRIER_DIR), "--out-dir", str(out_ok), "--prefix", "ZC"])
    assert rc_ok == 0
    out_json = json.loads(capsys.readouterr().out)
    assert out_json["checklist_covered_components"] == 46
    assert (out_ok / "board_pins.h").is_file()
    assert (out_ok / "soldering_checklist.md").is_file()
    assert (out_ok / "handoff_manifest.json").is_file()
