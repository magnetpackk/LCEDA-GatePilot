"""Unit and integration tests for M1: V3 eventual-consistency parser and lceda-pro CLI bridge."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from lceda_gatepilot.eda_bridge import EdaBridge, parse_version_tuple
from lceda_gatepilot.eprj3_parser import (
    decode_v3_path,
    parse_eprj3_project,
    parse_v3_file,
    transform_pcb_point,
)


REAL_ZC_DIR = Path(__file__).resolve().parent.parent / "cases" / "case03_s31_voice_carrier_4layer"


def test_parse_version_tuple() -> None:
    assert parse_version_tuple("JLCEDA Pro 4.1.126.e878aa07") == (4, 1, 126)
    assert parse_version_tuple("JLCEDA Pro 4.1.70") == (4, 1, 70)
    assert parse_version_tuple("no version here") is None


def test_v3_scope_isolation_and_delete_recovery(tmp_path: Path) -> None:
    epcb = tmp_path / "test.epcb2"
    lines = [
        '{"type":"DOCHEAD","ticket":1}||{"docType":"PCB","uuid":"pcb-uuid","client":"cA"}|',
        '{"type":"META","id":"META","ticket":2}||{"title":"MainBoard"}|',
        '{"type":"STRING","id":"s1","ticket":3}||{"layerId":3,"text":"V1","x":0,"y":0}|',
        '{"type":"STRING","id":"s1","ticket":5}||""|',
        '{"type":"STRING","id":"s1","ticket":6}||{"layerId":3,"text":"RESTORED","x":100,"y":200}|',
        '{"type":"STRING","id":"s2","ticket":4}|||',
        '{"type":"DOCHEAD","ticket":1}||{"docType":"FOOTPRINT","uuid":"fp-uuid","client":"cB"}|',
        '{"type":"META","id":"META","ticket":2}||{"title":"FP_ONLY"}|',
    ]
    epcb.write_text("\n".join(lines) + "\n", encoding="utf-8")

    scopes = parse_v3_file(epcb)
    assert len(scopes) == 2
    assert scopes[0].title == "MainBoard"
    assert scopes[1].title == "FP_ONLY"
    assert ("STRING", "s1") in scopes[0].active_records
    assert scopes[0].active_records[("STRING", "s1")].payload["text"] == "RESTORED"
    assert ("STRING", "s2") not in scopes[0].active_records
    assert scopes[0].max_ticket == 6


def test_bottom_component_2d_transform_matches_verified_contract() -> None:
    # 验证底层 U3 @ 90° (20.500mm, 36.500mm) 与 local (-225, -185.04) mil -> Pad1 与 Pad12 实测坐标
    cx_mil = 20.500 / 0.0254
    cy_mil = 36.500 / 0.0254
    # Pad 12: (175, 185.04) mil -> 实测 MIC_WS_3V 走线起点 (25.199, 40.945)
    bx, by = transform_pcb_point(175.0, 185.04, cx_mil, cy_mil, 90.0, is_bottom=True)
    assert math.isclose(bx, 25.200, abs_tol=0.005)
    assert math.isclose(by, 40.945, abs_tol=0.005)

    # 验证底层 J_LCD @ 180° (25.000mm, 13.100mm), Pad 2 (6.350, 9.040) mm -> (18.650, 22.140)
    jlcd_cx = 25.000 / 0.0254
    jlcd_cy = 13.100 / 0.0254
    bx2, by2 = transform_pcb_point(6.350 / 0.0254, 9.040 / 0.0254, jlcd_cx, jlcd_cy, 180.0, is_bottom=True)
    assert math.isclose(bx2, 18.650, abs_tol=0.005)
    assert math.isclose(by2, 22.140, abs_tol=0.005)


def test_decode_v3_path_rect_and_poly() -> None:
    polys = decode_v3_path([["R", 0, 1000, 500, 400, 0, 0]], 0.0254)
    assert len(polys) == 1
    xs = [p[0] for p in polys[0]]
    ys = [p[1] for p in polys[0]]
    assert math.isclose(min(xs), 0.0, abs_tol=1e-6)
    assert math.isclose(max(xs), 12.7, abs_tol=1e-4)
    assert math.isclose(min(ys), 600 * 0.0254, abs_tol=1e-4)
    assert math.isclose(max(ys), 1000 * 0.0254, abs_tol=1e-4)


@pytest.mark.skipif(not REAL_ZC_DIR.exists(), reason="Real ZeroCarrier project directory not present")
def test_real_zerocarrier_project_parse_and_cli_validate() -> None:
    snap = parse_eprj3_project(REAL_ZC_DIR)
    assert snap.unknown_record_counts == {}
    assert len(snap.components) >= 46
    assert snap.board_bbox_mm is not None
    x0, y0, x1, y1 = snap.board_bbox_mm
    assert math.isclose(x1 - x0, 48.0, abs_tol=0.2)
    assert math.isclose(y1 - y0, 75.0, abs_tol=0.2)
    assert any(r.is_rf_keepout for r in snap.regions)
    assert any(h.width_mm > 2.9 for h in snap.holes)  # 3.0mm INMP441 mic hole
    assert all(not p.stale_poured for p in snap.pours)

    u1 = next(c for c in snap.components if c.designator == "U1")
    u1_nets = {p.num: p.net for p in u1.pads}
    assert u1_nets["1"] == "I2S_DOUT"
    assert u1_nets["15"] == "PA_SD"
    assert u1_nets["5"] == "VBAT_ADC"

    bridge = EdaBridge()
    if bridge.exe_path:
        reports = bridge.validate_project(REAL_ZC_DIR)
        assert reports and all(r.ok for r in reports)
