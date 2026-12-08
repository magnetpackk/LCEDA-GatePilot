from __future__ import annotations

import json
from pathlib import Path

from lceda_gatepilot.autofix import run_autofix
from lceda_gatepilot.dfm_engine import run_dfm_checks
from lceda_gatepilot.eda_bridge import EdaBridge
from lceda_gatepilot.eprj3_parser import parse_eprj3_project
from lceda_gatepilot.handoff import generate_handoff


REPO_ROOT = Path(__file__).resolve().parent.parent
CASES_DIR = REPO_ROOT / "cases"


def test_all_three_cases_pass_native_cli_validate_and_match_expected() -> None:
    bridge = EdaBridge()
    assert bridge.exe_path is not None

    for cid in (
        "case01_typec_ldo_power",
        "case02_buggy_mcu_benchmark",
        "case03_s31_voice_carrier_4layer",
    ):
        cdir = CASES_DIR / cid
        exp = json.loads((cdir / "expected.json").read_text(encoding="utf-8"))

        vals = bridge.validate_project(cdir, lenient=False)
        assert vals, f"{cid} 未校验到任何文件"
        assert all(v.ok and v.errors == 0 for v in vals), f"{cid} 未通过原生 CLI format validate"

        snap = parse_eprj3_project(cdir)
        rep = run_dfm_checks(snap)
        assert rep.verdict == exp["dfm_verdict"], f"{cid}: expected {exp['dfm_verdict']}, got {rep.verdict}"
        if exp["dfm_verdict"] != "BLOCK":
            assert sum(g.block_count for g in rep.gates.values()) == 0
        else:
            assert rep.gates["G1_SILK_OVER_PAD"].warn_count >= 1
            assert rep.gates["G2_VIA_TO_MASK"].block_count >= 1
            assert rep.gates["G3_RF_KEEPOUT"].block_count >= 1
            assert rep.gates["G4_NPTH_CLEARANCE"].block_count >= 1
            assert rep.gates["G5_BOM_LCSC"].warn_count >= 1


def test_case02_closed_loop_autofix_syncs_bom_and_reduces_silk_warns(tmp_path: Path) -> None:
    c2 = CASES_DIR / "case02_buggy_mcu_benchmark"
    bom_map = json.loads((c2 / "bom_map.json").read_text(encoding="utf-8"))
    out_dir = tmp_path / "case02_fixed"

    diff, _, rep_after = run_autofix(
        project_dir=c2,
        out_dir=out_dir,
        bom_map=bom_map,
        run_cli_validate=True,
    )
    assert diff.validation_passed is True
    assert diff.electrical_invariant_ok is True
    assert diff.non_target_invariant_ok is True
    assert diff.warn_after < diff.warn_before
    assert rep_after.gates["G5_BOM_LCSC"].status == "PASS"


def test_case03_handoff_and_repo_competition_compliance(tmp_path: Path) -> None:
    c3 = CASES_DIR / "case03_s31_voice_carrier_4layer"
    hres = generate_handoff(
        project_dir=c3,
        out_dir=tmp_path / "case03_h",
        mcu_designator="U1",
        template="esp-idf",
        macro_prefix="ZC",
    )
    assert hres.checklist_covered_components == 46
    assert hres.checklist_coverage_pct == 100.0

    for sp in (REPO_ROOT / "SKILL.md", REPO_ROOT / "skills" / "lceda-gatepilot" / "SKILL.md"):
        assert sp.is_file()
        txt = sp.read_text(encoding="utf-8")
        assert "name: lceda-gatepilot" in txt

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "#嘉立创EDA AI生态热身赛" in readme
    for m in ("M1", "M2", "M3", "M4", "M5"):
        assert m in readme

    report = REPO_ROOT / "benchmarks" / "multi_vendor_report.md"
    assert report.is_file()
    rtext = report.read_text(encoding="utf-8")
    assert "# Multi-Vendor Hardware Review Benchmark" in rtext
