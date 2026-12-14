from __future__ import annotations

import json
import sys
from pathlib import Path

from lceda_gatepilot.cli import main as cli_main
from lceda_gatepilot.dfm_engine import run_dfm_checks
from lceda_gatepilot.eprj3_parser import parse_eprj3_project
from lceda_gatepilot.llm_providers import (
    VENDOR_PRESETS,
    ProviderResponse,
    ProviderSpec,
    _sanitize_error,
    spec_from_preset,
)
from lceda_gatepilot.reviewer import (
    arbitrate_findings,
    build_dossier,
    parse_and_validate_review,
    run_multi_model_review,
    run_vendor_benchmark,
)


ZEROCARRIER_DIR = Path(__file__).resolve().parent.parent / "cases" / "case03_s31_voice_carrier_4layer"


def test_vendor_presets_include_domestic_and_local_models() -> None:
    for required in ("deepseek", "qwen", "glm", "kimi", "codex_sol", "devin_opus", "devin_swe", "devin_gemini"):
        assert required in VENDOR_PRESETS
    sp = spec_from_preset("deepseek", timeout_s=30.0)
    assert sp.protocol == "openai_compat"
    assert sp.api_key_env == "DEEPSEEK_API_KEY"


def test_sanitize_error_redacts_api_key() -> None:
    secret = "sk-secret-1234567890"
    sanitized = _sanitize_error(f"HTTP 403 error using {secret} on endpoint", secret)
    assert secret not in sanitized
    assert "***" in sanitized


def test_dossier_is_deterministic_and_blind_strips_dfm() -> None:
    snap = parse_eprj3_project(ZEROCARRIER_DIR)
    dfm = run_dfm_checks(snap)

    text1, h1 = build_dossier(snap, dfm_report=dfm, blind=False)
    text2, h2 = build_dossier(snap, dfm_report=dfm, blind=False)
    assert h1 == h2
    assert "Deterministic DFM Gate Summary" in text1

    blind_text, blind_hash = build_dossier(snap, dfm_report=dfm, blind=True)
    assert blind_hash != h1
    assert "Deterministic DFM Gate Summary" not in blind_text
    assert "ESP32-S31-Zero" in blind_text


def test_parse_and_validate_review_detects_repaired_json_and_hallucinations() -> None:
    snap = parse_eprj3_project(ZEROCARRIER_DIR)
    # 含 markdown 代码围栏（应判 repaired），且包含 1 个真实目标 U1 与 1 个虚构目标 U999
    raw = """分析如下：
```json
{
  "schema_version": "review_finding_v1",
  "verdict": "CONDITIONAL_PASS",
  "summary": "整体干净",
  "findings": [
    {
      "category": "PIN_STRAPPING",
      "severity": "P2",
      "target": "U1.15",
      "evidence": "PA_SD 连至 LP_GPIO0",
      "recommendation": "深睡前保持锁低"
    },
    {
      "category": "POWER_RAIL",
      "severity": "P0",
      "target": "U999",
      "evidence": "虚构器件",
      "recommendation": "不应信任"
    }
  ]
}
```"""
    resp = ProviderResponse(
        vendor_id="mock_v",
        protocol="mock",
        requested_model="m1",
        returned_model="m1",
        status="OK",
        raw_text=raw,
        latency_ms=42,
    )
    vr = parse_and_validate_review(resp, snap)
    assert vr.status == "OK"
    assert vr.parse_mode == "repaired"
    assert vr.hallucination_count == 1
    assert vr.findings[0].hallucinated is False
    assert vr.findings[1].hallucinated is True

    bad_resp = ProviderResponse(
        vendor_id="mock_bad",
        protocol="mock",
        requested_model="m1",
        returned_model="m1",
        status="OK",
        raw_text="not json at all",
    )
    bad_vr = parse_and_validate_review(bad_resp, snap)
    assert bad_vr.status == "PARSE_ERROR"

    schema_bad = ProviderResponse(
        vendor_id="mock_schema",
        protocol="mock",
        requested_model="m1",
        returned_model="m1",
        status="OK",
        raw_text='{"verdict": "PASS"}',
    )
    schema_vr = parse_and_validate_review(schema_bad, snap)
    assert schema_vr.status == "SCHEMA_ERROR"


def test_arbitrate_and_graceful_degradation_on_timeout() -> None:
    snap = parse_eprj3_project(ZEROCARRIER_DIR)
    specs = [
        ProviderSpec(vendor_id="vendor_a", protocol="mock", model="mA"),
        ProviderSpec(vendor_id="vendor_b", protocol="mock", model="mB"),
        ProviderSpec(vendor_id="vendor_timeout", protocol="mock", model="mT"),
    ]

    def fake_invoker(sp: ProviderSpec, _sys: str, _usr: str) -> ProviderResponse:
        if sp.vendor_id == "vendor_timeout":
            return ProviderResponse(
                vendor_id=sp.vendor_id,
                protocol="mock",
                requested_model=sp.model,
                returned_model="",
                status="TIMEOUT",
                error_message="simulated timeout",
                latency_ms=5000,
            )
        sev = "P1" if sp.vendor_id == "vendor_a" else "P2"
        payload = {
            "schema_version": "review_finding_v1",
            "verdict": "CONDITIONAL_PASS",
            "summary": "ok",
            "findings": [
                {
                    "category": "POWER_RAIL",
                    "severity": sev,
                    "target": "VBAT_ADC",
                    "evidence": "R5=200k R6=100k",
                    "recommendation": "保持 1/3 分压校准",
                }
            ],
        }
        return ProviderResponse(
            vendor_id=sp.vendor_id,
            protocol="mock",
            requested_model=sp.model,
            returned_model=sp.model,
            status="OK",
            raw_text=json.dumps(payload, ensure_ascii=False),
            latency_ms=100,
        )

    rep = run_multi_model_review(snap, specs, blind=True, max_workers=3, invoker=fake_invoker)
    assert rep.configured_vendors == 3
    assert rep.valid_vendors == 2
    assert len(rep.failed_vendors) == 1
    assert rep.failed_vendors[0]["vendor_id"] == "vendor_timeout"
    assert rep.overall_verdict == "CONDITIONAL_PASS"
    assert len(rep.consensus_findings) == 1
    assert rep.consensus_findings[0].support_count == 2
    assert len(rep.disagreements) == 1
    assert rep.disagreements[0].has_severity_disagreement is True


def test_benchmark_runner_counts_failures_in_denominator_and_writes_manifests(tmp_path: Path) -> None:
    case_dir = tmp_path / "case_sample"
    case_dir.mkdir()
    # 复制 ZeroCarrier 作为评测输入，并附加 expected.json
    import shutil

    shutil.copytree(ZEROCARRIER_DIR, case_dir / "proj", dirs_exist_ok=True)
    proj_dir = case_dir / "proj"
    (proj_dir / "expected.json").write_text(
        json.dumps(
            {
                "allowed_verdicts": ["PASS", "CONDITIONAL_PASS"],
                "must_find_any_targets": ["U1", "VBAT_ADC"],
                "max_hallucinations": 0,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    specs = [
        ProviderSpec(vendor_id="pass_vendor", protocol="mock", model="m1"),
        ProviderSpec(vendor_id="fail_vendor", protocol="mock", model="m2"),
    ]

    def fake_bench_invoker(sp: ProviderSpec, _sys: str, _usr: str) -> ProviderResponse:
        if sp.vendor_id == "fail_vendor":
            return ProviderResponse(
                vendor_id=sp.vendor_id,
                protocol="mock",
                requested_model=sp.model,
                returned_model="",
                status="AUTH_ERROR",
                error_message="missing key",
                latency_ms=12,
            )
        return ProviderResponse(
            vendor_id=sp.vendor_id,
            protocol="mock",
            requested_model=sp.model,
            returned_model=sp.model,
            status="OK",
            raw_text=json.dumps(
                {
                    "schema_version": "review_finding_v1",
                    "verdict": "PASS",
                    "summary": "clean",
                    "findings": [
                        {
                            "category": "POWER_RAIL",
                            "severity": "INFO",
                            "target": "VBAT_ADC",
                            "evidence": "1/3 divider verified",
                            "recommendation": "none",
                        }
                    ],
                }
            ),
            latency_ms=55,
        )

    out_root = tmp_path / "bench_out"
    run_dir, summary = run_vendor_benchmark(
        case_dirs=[proj_dir],
        specs=specs,
        out_root=out_root,
        run_id="test_run_01",
        blind=False,
        attempts=2,
        max_workers=2,
        invoker=fake_bench_invoker,
    )

    assert summary["qualified_vendors"] == 1
    assert summary["configured_vendors"] == 2
    rows = {r["vendor_id"]: r for r in summary["rows"]}
    assert rows["pass_vendor"]["attempts_passed"] == 2
    assert rows["pass_vendor"]["attempts_total"] == 2
    assert rows["fail_vendor"]["attempts_passed"] == 0
    assert rows["fail_vendor"]["attempts_total"] == 2
    assert rows["fail_vendor"]["vendor_qualified"] is False

    manifest_ok = run_dir / "pass_vendor" / "proj" / "attempt_01" / "run_manifest.json"
    manifest_fail = run_dir / "fail_vendor" / "proj" / "attempt_02" / "run_manifest.json"
    assert manifest_ok.is_file()
    assert manifest_fail.is_file()
    mdata = json.loads(manifest_ok.read_text(encoding="utf-8"))
    assert mdata["python_version"] == sys.version.split()[0]
    assert mdata["gatepilot_version"] == "0.1.0"
    assert (out_root / "multi_vendor_report.md").is_file()


def test_cli_vendors_command(capsys) -> None:
    rc = cli_main(["vendors"])
    assert rc == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["count"] >= 18
    assert "deepseek" in data["vendors"]


def test_clean_pass_with_empty_findings_is_accepted_when_pass_allowed() -> None:
    from lceda_gatepilot.reviewer import VendorReviewResult, _evaluate_case_assertions

    vr_pass = VendorReviewResult(
        vendor_id="strict_v",
        model="m",
        returned_model="m",
        status="OK",
        parse_mode="strict",
        verdict="PASS",
        summary="clean",
        findings=[],
        hallucination_count=0,
    )
    ok_clean, _ = _evaluate_case_assertions(
        vr_pass,
        {"allowed_verdicts": ["PASS", "CONDITIONAL_PASS"], "must_find_any_targets": ["U2"]},
    )
    assert ok_clean is True

    # 当必须拦截 BLOCK 且目标不空时，不允许空 findings 蒙混过关
    vr_blk = VendorReviewResult(
        vendor_id="strict_v",
        model="m",
        returned_model="m",
        status="OK",
        parse_mode="strict",
        verdict="BLOCK",
        summary="blk",
        findings=[],
        hallucination_count=0,
    )
    ok_blk, _ = _evaluate_case_assertions(
        vr_blk,
        {"allowed_verdicts": ["BLOCK"], "must_find_any_targets": ["R7"]},
    )
    assert ok_blk is False
