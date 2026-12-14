"""Tests for M2: geometry engine, G1-G5 DFM checks, closed-loop V3 autofix, and regression diff."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from lceda_gatepilot.autofix import run_autofix
from lceda_gatepilot.dfm_engine import RuleProfile, run_dfm_checks
from lceda_gatepilot.eda_bridge import EdaBridge
from lceda_gatepilot.eprj3_parser import parse_eprj3_project, parse_v3_file


REAL_ZC_DIR = Path(__file__).resolve().parent.parent / "cases" / "case03_s31_voice_carrier_4layer"


def _build_synthetic_project(root: Path, with_plane: bool = False, stale_poured: bool = False) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "sch" / "S1").mkdir(parents=True)
    (root / "pcb").mkdir(parents=True)

    (root / "demo.eprj3").write_text(json.dumps({"name": "SyntheticDemo", "format": "folder"}), encoding="utf-8")

    sch_lines = [
        '{"type":"DOCHEAD","ticket":1}||{"docType":"SCH_PAGE","uuid":"sch1","client":"c1"}|',
        '{"type":"META","id":"META","ticket":2}||{"title":"P1"}|',
        '{"type":"COMPONENT","id":"comp_r1","ticket":3}||{"partId":"R0805.1","x":100,"y":100,"rotation":0,"attrs":{"DeviceName":"{\\"name\\":\\"10k\\",\\"uuid\\":\\"dev_r1\\"}"}}|',
        '{"type":"ATTR","id":"attr_r1_des","ticket":4}||{"parentId":"comp_r1","key":"Designator","value":"R1"}|',
    ]
    (root / "sch" / "S1" / "p1.esch2").write_text("\n".join(sch_lines) + "\n", encoding="utf-8")

    # PCB 包含主 PCB DOCHEAD + 末尾 FOOTPRINT DOCHEAD (验证插入不会落在末尾 FOOTPRINT 块!)
    pcb_lines = [
        '{"type":"DOCHEAD","ticket":1}||{"docType":"PCB","uuid":"pcb1","client":"c1"}|',
        '{"type":"META","id":"META","ticket":2}||{"title":"Board1"}|',
        '{"type":"LAYER","id":["LAYER",1],"ticket":3}||{"layerId":1,"layerType":"TOP","layerName":"Top","use":true}|',
        '{"type":"LAYER","id":["LAYER",2],"ticket":4}||{"layerId":2,"layerType":"BOTTOM","layerName":"Bottom","use":true}|',
        '{"type":"LAYER","id":["LAYER",3],"ticket":5}||{"layerId":3,"layerType":"TOP_SILK","layerName":"TopSilk","use":true}|',
        '{"type":"LAYER","id":["LAYER",11],"ticket":6}||{"layerId":11,"layerType":"OUTLINE","layerName":"Outline","use":true}|',
        '{"type":"LAYER","id":["LAYER",13],"ticket":7}||{"layerId":13,"layerType":"DOCUMENT","layerName":"Document","use":true}|',
    ]
    if with_plane:
        pcb_lines.append('{"type":"LAYER","id":["LAYER",15],"ticket":8}||{"layerId":15,"layerType":"PLANE","layerName":"Inner1","use":true}|')

    pcb_lines.extend(
        [
            # 30x30 mm 板框 (1181.1 mil)
            '{"type":"POLY","id":"outline1","ticket":10}||{"layerId":11,"width":6,"path":[0,0,"L",1181.1,0,1181.1,1181.1,0,1181.1,0,0]}|',
            # R1 在 (10mm, 10mm) = (393.7, 393.7) mil
            '{"type":"COMPONENT","id":"comp_r1","ticket":11}||{"layerId":1,"x":393.7,"y":393.7,"angle":0,"attrs":{"DeviceName":"{\\"name\\":\\"10k\\",\\"uuid\\":\\"dev_r1\\"}"}}|',
            '{"type":"ATTR","id":"pcb_r1_fp","ticket":12}||{"parentId":"comp_r1","key":"Footprint","value":"fp_r0805","layerId":3}|',
            '{"type":"ATTR","id":"pcb_r1_des","ticket":13}||{"parentId":"comp_r1","key":"Designator","value":"R1","layerId":3,"x":358.0,"y":393.7,"valueVisible":true,"fontSize":45,"origin":"CENTER_MIDDLE"}|',
            '{"type":"PAD_NET","id":["PAD_NET","comp_r1","1","p1"],"ticket":14}||{"padNet":"VCC"}|',
            '{"type":"PAD_NET","id":["PAD_NET","comp_r1","2","p2"],"ticket":15}||{"padNet":"GND"}|',
            # 异网过孔紧挨焊盘 1 (x=358-20=338? 358.0 - 39.37 = 318.6 -> 距焊盘边缘仅 0.06mm)
            '{"type":"VIA","id":"via_bad","ticket":16}||{"netName":"SIG_A","centerX":358.0,"centerY":435.0,"holeDiameter":12,"viaDiameter":24,"topSolderExpansion":0}|',
            # RF 禁止区：x=[20..30]mm, y=[20..30]mm
            '{"type":"REGION","id":"reg_rf","ticket":17}||{"layerId":12,"regionType":"PROHIBIT","name":"PROHIBIT","prohibitType":["TRACK","COPPER","PLANE"],"path":[["R",787.4,1181.1,393.7,393.7,0,0]]}|',
            # 侵入禁止区的丝印 STRING
            '{"type":"STRING","id":"str_rf","ticket":18}||{"layerId":3,"x":984.0,"y":984.0,"text":"ANT_LBL","fontSize":40,"origin":"CENTER_MIDDLE","angle":0}|',
            # 铺铜 + 填充 (含铜落入 NPTH 孔检查)
            '{"type":"POUR","id":"pour1","ticket":20}||{"layerId":1,"netName":"GND","name":"TOP_GND","path":[0,0,"L",500,0,500,500,0,500,0,0]}|',
            f'{{"type":"POURED","id":["POURED","pour1"],"ticket":{19 if stale_poured else 21}}}||{{"pourFill":[{{"fill":true,"path":[[0,0,"L",40,0,40,40,0,40,0,0]]}}]}}|',
            # 位于铜区内部的 Ø2mm NPTH 孔 (5mm, 5mm) -> (196.85, 196.85) mil (inside 0..10.16mm fill!)
            '{"type":"PAD","id":"npth1","ticket":22}||{"layerId":12,"num":"","centerX":196.85,"centerY":196.85,"plated":false,"hole":{"holeType":"ROUND","width":78.74,"height":78.74},"defaultPad":{"padType":"ELLIPSE","width":0.04,"height":0.04}}|',
            # 最后一个 DOCHEAD 是 FOOTPRINT（故意放在末尾测试写入作用域隔离）
            '{"type":"DOCHEAD","ticket":1}||{"docType":"FOOTPRINT","uuid":"fp_r0805","client":"c1"}|',
            '{"type":"META","id":"META","ticket":2}||{"title":"R0805"}|',
            '{"type":"PAD","id":"p1","ticket":3}||{"layerId":1,"num":"1","centerX":-35.43,"centerY":0,"defaultPad":{"padType":"RECT","width":47.24,"height":51.18}}|',
            '{"type":"PAD","id":"p2","ticket":4}||{"layerId":1,"num":"2","centerX":35.43,"centerY":0,"defaultPad":{"padType":"RECT","width":47.24,"height":51.18}}|',
        ]
    )
    (root / "pcb" / "board.epcb2").write_text("\n".join(pcb_lines) + "\n", encoding="utf-8")
    return root


def test_plane_and_stale_poured_force_incomplete(tmp_path: Path) -> None:
    proj = _build_synthetic_project(tmp_path / "proj_inc", with_plane=True, stale_poured=True)
    snap = parse_eprj3_project(proj)
    rep = run_dfm_checks(snap)
    assert rep.verdict != "PASS"
    assert any(f.severity == "INCOMPLETE" and "Inner1" in f.message for f in rep.findings)
    assert any(f.severity == "INCOMPLETE" and "POURED" in f.message for f in rep.findings)


def test_dfm_catches_all_5_gates_and_autofix_inserts_into_pcb_scope(tmp_path: Path) -> None:
    proj = _build_synthetic_project(tmp_path / "proj_bad")
    snap = parse_eprj3_project(proj)
    rep = run_dfm_checks(snap)

    assert rep.verdict == "BLOCK"
    assert rep.gates["G1_SILK_OVER_PAD"].warn_count >= 1
    assert rep.gates["G2_VIA_TO_MASK"].warn_count >= 1 or rep.gates["G2_VIA_TO_MASK"].block_count >= 1
    assert rep.gates["G3_RF_KEEPOUT"].warn_count >= 1
    assert rep.gates["G4_NPTH_CLEARANCE"].block_count == 1  # 孔完全被铜包住 -> 0.000mm
    assert rep.gates["G5_BOM_LCSC"].block_count >= 1

    fixed_dir = tmp_path / "proj_fixed"
    diff, _, rep_after = run_autofix(
        proj,
        fixed_dir,
        bom_map={"R1": {"supplier_part": "C149504"}},
        run_cli_validate=False,
    )
    assert diff.electrical_invariant_ok is True
    assert diff.non_target_invariant_ok is True
    assert rep_after.gates["G5_BOM_LCSC"].status == "PASS"
    assert rep_after.gates["G1_SILK_OVER_PAD"].warn_count == 0
    assert rep_after.gates["G3_RF_KEEPOUT"].warn_count == 0

    # 验证写回的行落在 PCB DOCHEAD 片段内，而不是最后的 FOOTPRINT 片段
    scopes = parse_v3_file(fixed_dir / "pcb" / "board.epcb2")
    assert scopes[0].doc_type == "PCB"
    assert scopes[-1].doc_type == "FOOTPRINT"
    assert len(scopes[-1].records) == 3  # 末尾 FOOTPRINT 未被污染！
    assert any(r.rec_type == "ATTR" and isinstance(r.payload, dict) and r.payload.get("key") == "Supplier Part" for r in scopes[0].records)


def test_p0_path_containment_and_incomplete_guards(tmp_path: Path) -> None:
    proj = _build_synthetic_project(tmp_path / "proj_safe")

    # P0-1: 拒绝相同、子目录、父目录以及非空陌生目录覆盖
    for bad_dst in (proj, proj / "sub_out", tmp_path):
        with pytest.raises(ValueError):
            run_autofix(proj, bad_dst, run_cli_validate=False)

    stranger = tmp_path / "non_empty_stranger"
    stranger.mkdir()
    (stranger / "important.txt").write_text("keep me", encoding="utf-8")
    with pytest.raises(ValueError):
        run_autofix(proj, stranger, run_cli_validate=False)
    assert (stranger / "important.txt").exists()

    # P0-2: 缺少 PCB 文件时必须报 INCOMPLETE（严禁 PASS）
    no_pcb = tmp_path / "no_pcb_proj"
    no_pcb.mkdir()
    (no_pcb / "empty.eprj3").write_text('{"name":"EmptyPcb"}', encoding="utf-8")
    snap_empty = parse_eprj3_project(no_pcb)
    rep_empty = run_dfm_checks(snap_empty)
    assert rep_empty.verdict == "INCOMPLETE"

    # P0-2: 未知记录类型必须降级为 INCOMPLETE
    snap_unk = parse_eprj3_project(proj)
    snap_unk.unknown_record_counts["MYSTERY_COPPER"] = 1
    assert run_dfm_checks(snap_unk).verdict in ("BLOCK", "INCOMPLETE")


def test_poured_hole_void_clearance_and_rule_validation(tmp_path: Path) -> None:
    # 构造一个带洞 POURED：外框 [0..20mm]，内洞 [6..14mm]，NPTH 孔在中心 (10mm, 10mm) Ø2mm -> 距内洞壁 3.0mm -> G4 应 PASS！
    proj = tmp_path / "hole_void"
    (proj / "sch" / "S1").mkdir(parents=True)
    (proj / "pcb").mkdir(parents=True)
    (proj / "void.eprj3").write_text('{"name":"VoidCheck"}', encoding="utf-8")
    pcb_lines = [
        '{"type":"DOCHEAD","ticket":1}||{"docType":"PCB","uuid":"pcb1","client":"c1"}|',
        '{"type":"META","id":"META","ticket":2}||{"title":"B"}|',
        '{"type":"LAYER","id":["LAYER",1],"ticket":3}||{"layerId":1,"layerType":"TOP","layerName":"Top","use":true}|',
        '{"type":"LAYER","id":["LAYER",11],"ticket":4}||{"layerId":11,"layerType":"OUTLINE","layerName":"Out","use":true}|',
        '{"type":"POLY","id":"o1","ticket":5}||{"layerId":11,"width":6,"path":[0,0,"L",1000,0,1000,1000,0,1000,0,0]}|',
        '{"type":"POUR","id":"pour1","ticket":6}||{"layerId":1,"netName":"GND","name":"G","path":[0,0,"L",800,0,800,800,0,800,0,0]}|',
        # 10mil 坐标: [0..80]*0.254=[0..20.32]mm, 内洞 [24..56]*0.254=[6.096..14.224]mm
        '{"type":"POURED","id":["POURED","pour1"],"ticket":7}||{"pourFill":[{"fill":true,"path":[[0,0,"L",80,0,80,80,0,80,0,0],[24,24,"L",56,24,56,56,24,56,24,24]]}]}|',
        # NPTH Ø2.0mm 在 (10.16mm, 10.16mm) = (400, 400) mil -> 距内洞四壁均 3.064mm >> 0.25mm
        '{"type":"PAD","id":"h1","ticket":8}||{"layerId":12,"num":"","centerX":400,"centerY":400,"plated":false,"hole":{"holeType":"ROUND","width":78.74,"height":78.74},"defaultPad":{"padType":"ELLIPSE","width":0.04,"height":0.04}}|',
    ]
    (proj / "pcb" / "b.epcb2").write_text("\n".join(pcb_lines) + "\n", encoding="utf-8")
    snap = parse_eprj3_project(proj)
    rep = run_dfm_checks(snap)
    assert rep.gates["G4_NPTH_CLEARANCE"].status == "PASS"

    with pytest.raises(ValueError):
        RuleProfile(via_to_mask_block_mm=0.2, via_to_mask_warn_mm=0.1).validate()


def test_merged_duplicate_dochead_and_cli_exit_codes(tmp_path: Path) -> None:
    from lceda_gatepilot.cli import main
    from lceda_gatepilot.eprj3_parser import merge_logical_scopes

    epcb = tmp_path / "dup.epcb2"
    lines = [
        '{"type":"DOCHEAD","ticket":1}||{"docType":"PCB","uuid":"u1","client":"c1"}|',
        '{"type":"STRING","id":"s1","ticket":2}||{"layerId":3,"text":"OLD","x":0,"y":0}|',
        '{"type":"DELETE_DOC","id":"DELETE_DOC","ticket":3}||{"isDelete":true}|',
        '{"type":"DOCHEAD","ticket":4}||{"docType":"PCB","uuid":"u1","client":"c1"}|',
        '{"type":"DELETE_DOC","id":"DELETE_DOC","ticket":5}||""|',
        '{"type":"STRING","id":"s1","ticket":6}||{"layerId":3,"text":"NEW","x":10,"y":10}|',
    ]
    epcb.write_text("\n".join(lines) + "\n", encoding="utf-8")
    merged = merge_logical_scopes(parse_v3_file(epcb), epcb.name)
    assert len(merged) == 1
    assert merged[0].deleted_doc is False
    assert merged[0].active_records[("STRING", "s1")].payload["text"] == "NEW"

    # 测试 CLI 退出码：缺失路径 -> 3
    assert main(["check", str(tmp_path / "nonexistent")]) == 3


@pytest.mark.skipif(not REAL_ZC_DIR.exists(), reason="Real ZeroCarrier project not present")
def test_real_zerocarrier_calibrated_and_cli_validated_autofix(tmp_path: Path) -> None:
    snap = parse_eprj3_project(REAL_ZC_DIR)
    prof = RuleProfile(rf_keepout_ignore_components=("U1",))
    rep = run_dfm_checks(snap, prof)
    assert rep.gates["G3_RF_KEEPOUT"].status == "PASS"
    assert rep.gates["G4_NPTH_CLEARANCE"].status == "PASS"
    assert rep.gates["G5_BOM_LCSC"].status == "PASS"
    assert rep.metrics["block_total"] == 0

    out_copy = tmp_path / "zc_fixed"
    bridge = EdaBridge()
    diff, _, rep_after = run_autofix(
        REAL_ZC_DIR,
        out_copy,
        profile=prof,
        run_cli_validate=bool(bridge.exe_path),
    )
    assert diff.electrical_invariant_ok is True
    if bridge.exe_path:
        assert diff.validation_passed is True
    assert rep_after.metrics["block_total"] == 0
    assert diff.warn_after <= diff.warn_before
