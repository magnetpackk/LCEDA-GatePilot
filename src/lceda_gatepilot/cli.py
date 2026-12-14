"""Command-line entry point for LCEDA-GatePilot."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

from . import __version__
from .autofix import run_autofix
from .bom_pack import ALLOWED_SPARE_MODES, generate_bom_pack
from .dfm_engine import RuleProfile, run_dfm_checks
from .eda_bridge import MIN_SUPPORTED_VERSION, EdaBridge, EdaBridgeError
from .enclosure import generate_enclosure
from .eprj3_parser import parse_eprj3_project
from .gerber_verify import verify_gerber_package
from .handoff import ALLOWED_TEMPLATES, generate_handoff
from .llm_providers import VENDOR_PRESETS, spec_from_preset
from .netlist_assert import run_netlist_assertions
from .reviewer import run_multi_model_review, run_vendor_benchmark
from .scaffold import HOLE_SPECS_MM, TEMPLATE_CASE_MAP, generate_scaffold
from .wish import (
    ALLOWED_OPTIONS,
    ALLOWED_POWER_MODES,
    ALLOWED_SKILL_LEVELS,
    ALLOWED_WIRELESS_MODES,
    confirm_journey_stage,
    run_wish,
)


def _print_json(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _ensure_safe_output_path(out_file: Path, protected_paths: list[Path]) -> None:
    rp = out_file.resolve()
    try:
        if out_file.is_symlink():
            raise ValueError(f"输出路径 ({rp}) 为符号链接（含悬空符号链接），已拒绝覆盖")
    except OSError:
        pass
    if out_file.exists() and not out_file.is_dir():
        try:
            if out_file.stat().st_nlink > 1:
                raise ValueError(f"输出路径 ({rp}) 存在多硬链接，已拒绝覆盖")
        except OSError:
            pass
    for prot in protected_paths:
        pp = prot.resolve()
        if rp == pp or rp.is_relative_to(pp):
            raise ValueError(f"输出路径 ({rp}) 不得覆盖或位于受保护输入路径 ({pp}) 内部")
        if out_file.exists() and prot.exists():
            try:
                if os.path.samefile(out_file, prot):
                    raise ValueError(f"输出路径 ({rp}) 与受保护输入 ({pp}) 指向同一物理文件实体")
            except OSError:
                pass


def _ensure_safe_output_file(out_file: Path, project_dir: Path) -> None:
    _ensure_safe_output_path(out_file, [project_dir])


def _load_rule_profile(args: argparse.Namespace) -> RuleProfile:
    if not getattr(args, "profile", None):
        return RuleProfile()
    raw = json.loads(Path(args.profile).read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("RuleProfile JSON 顶层必须为对象")
    allowed = {
        "name",
        "default_solder_mask_exp_mm",
        "silk_tangency_tol_mm",
        "via_to_mask_block_mm",
        "via_to_mask_warn_mm",
        "npth_copper_block_mm",
        "npth_copper_warn_mm",
        "rf_keepout_ignore_nets",
        "rf_keepout_ignore_components",
        "bom_allow_missing_prefixes",
        "bom_allow_missing_keywords",
    }
    unknown = set(raw) - allowed
    if unknown:
        raise ValueError(f"RuleProfile 包含未知配置字段：{sorted(unknown)}")

    def _str_tuple(key: str, default: tuple[str, ...]) -> tuple[str, ...]:
        if key not in raw or raw[key] is None:
            return default
        val = raw[key]
        if not isinstance(val, list):
            raise ValueError(f"RuleProfile.{key} 必须为 JSON 数组，收到：{type(val).__name__}")
        return tuple(str(x) for x in val)

    def _finite_float(key: str, default: float) -> float:
        val = float(raw.get(key, default))
        if not math.isfinite(val):
            raise ValueError(f"RuleProfile.{key} 必须为有限数字")
        return val

    prof = RuleProfile(
        name=str(raw.get("name", "custom_profile")),
        default_solder_mask_exp_mm=_finite_float("default_solder_mask_exp_mm", 0.0508),
        silk_tangency_tol_mm=_finite_float("silk_tangency_tol_mm", 0.005),
        via_to_mask_block_mm=_finite_float("via_to_mask_block_mm", 0.08),
        via_to_mask_warn_mm=_finite_float("via_to_mask_warn_mm", 0.12),
        npth_copper_block_mm=_finite_float("npth_copper_block_mm", 0.20),
        npth_copper_warn_mm=_finite_float("npth_copper_warn_mm", 0.25),
        rf_keepout_ignore_nets=_str_tuple("rf_keepout_ignore_nets", ()),
        rf_keepout_ignore_components=_str_tuple("rf_keepout_ignore_components", ()),
        bom_allow_missing_prefixes=_str_tuple("bom_allow_missing_prefixes", RuleProfile.bom_allow_missing_prefixes),
        bom_allow_missing_keywords=_str_tuple("bom_allow_missing_keywords", RuleProfile.bom_allow_missing_keywords),
    )
    prof.validate()
    return prof


def cmd_doctor(args: argparse.Namespace) -> int:
    detection = EdaBridge.detect_installations(explicit=args.eda_exe, probe_help=True)
    sel_exe = detection.selected.executable if detection.selected else None
    bridge = EdaBridge(exe_path=sel_exe)
    result: dict[str, object] = {
        "gatepilot_version": __version__,
        "executable": bridge.exe_path.as_posix() if bridge.exe_path else None,
        "detection": detection.to_dict(),
    }
    if not bridge.exe_path:
        result["ok"] = False
        result["ready_for_write"] = False
        result["error"] = "未找到嘉立创 EDA 专业版可执行文件 (lceda-pro / easyeda-pro)"
        _print_json(result)
        return 3
    if detection.selected and detection.selected.version_tuple is not None:
        sel = detection.selected
        min_ver_str = ".".join(str(x) for x in MIN_SUPPORTED_VERSION)
        help_info = {
            "header": f"{sel.product} {sel.version}",
            "version": sel.version,
            "version_tuple": list(sel.version_tuple),
            "meets_minimum": sel.meets_minimum,
            "minimum_required": min_ver_str,
            "supports_source_api": sel.supports_source_api,
            "supports_wait_barriers": sel.supports_wait_barriers,
        }
    else:
        help_info = bridge.get_help_header()
    doc_info = bridge.doctor()
    meets_min = bool(help_info.get("meets_minimum", False))
    installations = list(getattr(detection, "installations", None) or [])
    env_installs = [c for c in installations if str(getattr(c, "source", "")).startswith("env:")]
    explicit_locked = (args.eda_exe is not None) or (
        len(env_installs) == 1
        and bool(detection.selected and str(getattr(detection.selected, "source", "")).startswith("env:"))
    )
    ready_for_write = bool(meets_min and (not detection.ambiguous or explicit_locked))
    result.update(
        {
            "ok": meets_min,
            "ready_for_write": ready_for_write,
            "locked_by_explicit": explicit_locked,
            "cli_help": help_info,
            "doctor": doc_info,
        }
    )
    try:
        result["mode"] = bridge.mode_query()
    except EdaBridgeError as exc:
        result["mode"] = {"ok": False, "error": str(exc)}
    doc_val = doc_info.get("value") if isinstance(doc_info, dict) else None
    if isinstance(doc_val, dict) and doc_val.get("connected"):
        try:
            result["sessions"] = bridge.session_list()
        except EdaBridgeError as exc:
            result["sessions"] = {"ok": False, "error": str(exc)}
    _print_json(result)
    return 0 if meets_min else 3


def cmd_validate(args: argparse.Namespace) -> int:
    bridge = EdaBridge(exe_path=args.eda_exe)
    target = Path(args.project_dir)
    if not target.exists():
        raise FileNotFoundError(f"路径不存在：{target}")
    reports = (
        [bridge.validate_file(target, lenient=args.lenient)]
        if target.is_file()
        else bridge.validate_project(target, lenient=args.lenient)
    )
    ok = all(r.ok for r in reports) and len(reports) > 0
    payload = {
        "ok": ok,
        "files_checked": len(reports),
        "reports": [
            {
                "file": r.file_path,
                "ok": r.ok,
                "errors": r.errors,
                "warnings": r.warnings,
                "records": r.records,
                "problems": r.problems[:10],
            }
            for r in reports
        ],
    }
    _print_json(payload)
    if len(reports) == 0:
        return 2
    return 0 if ok else 3


def cmd_inspect(args: argparse.Namespace) -> int:
    proj_path = Path(args.project_dir)
    snap = parse_eprj3_project(proj_path)
    if args.out:
        out_p = Path(args.out)
        _ensure_safe_output_file(out_p, proj_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(snap.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "project_name": snap.project_name,
        "format_version": snap.format_version,
        "project_tree_sha256": snap.project_tree_sha256,
        "board_bbox_mm": snap.board_bbox_mm,
        "components_pcb": len(snap.components),
        "components_sch": len(snap.sch_components),
        "vias": len(snap.vias),
        "tracks": len(snap.tracks),
        "pours": len(snap.pours),
        "regions": len(snap.regions),
        "holes": len(snap.holes),
        "silk_items": len(snap.silk_items),
        "nets": len(snap.nets),
        "unresolved_footprints": snap.unresolved_footprints,
        "skipped_record_counts": snap.skipped_record_counts,
        "unknown_record_counts": snap.unknown_record_counts,
        "parse_errors": snap.parse_errors,
        "replay_warnings": len(snap.replay_warnings),
        "replay_conflicts": len(snap.replay_conflicts),
    }
    _print_json(summary)
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    proj_path = Path(args.project_dir)
    if args.out:
        protected = [proj_path]
        if getattr(args, "profile", None):
            protected.append(Path(args.profile))
        _ensure_safe_output_path(Path(args.out), protected)
    snap = parse_eprj3_project(proj_path)
    prof = _load_rule_profile(args)
    report = run_dfm_checks(snap, prof)
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    _print_json(report.to_dict())
    if report.verdict == "BLOCK":
        return 1
    if report.verdict == "INCOMPLETE":
        return 2
    return 0


def cmd_fix(args: argparse.Namespace) -> int:
    proj_path = Path(args.project_dir)
    prof = _load_rule_profile(args)
    if args.report:
        protected = [proj_path, Path(args.out_dir)]
        if getattr(args, "profile", None):
            protected.append(Path(args.profile))
        if getattr(args, "bom_map", None):
            protected.append(Path(args.bom_map))
        _ensure_safe_output_path(Path(args.report), protected)
    diff, _, _ = run_autofix(
        project_dir=proj_path,
        out_dir=args.out_dir,
        profile=prof,
        bom_map=args.bom_map,
        allow_doc_layer_fallback=args.allow_doc_layer,
        eda_exe=args.eda_exe,
        run_cli_validate=not args.skip_cli_validate,
        force_overwrite=args.force_overwrite,
    )
    if args.report:
        rp = Path(args.report)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(diff.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    _print_json(diff.to_dict())
    if diff.validation_passed is False or not diff.electrical_invariant_ok or not diff.non_target_invariant_ok:
        return 3
    if diff.verdict_after == "BLOCK":
        return 1
    if diff.verdict_after == "INCOMPLETE":
        return 2
    return 0


def cmd_vendors(_: argparse.Namespace) -> int:
    _print_json({"count": len(VENDOR_PRESETS), "vendors": VENDOR_PRESETS})
    return 0


def _parse_vendor_specs(raw_vendors: str, timeout_s: float) -> list:
    ids = [v.strip() for v in raw_vendors.split(",") if v.strip()]
    if not ids:
        raise ValueError("必须至少指定一个 --vendors 厂商 ID")
    seen: set[str] = set()
    for vid in ids:
        low = vid.lower()
        if low in seen:
            raise ValueError(f"--vendors 包含重复厂商 ID：{vid}（禁止重复刷票）")
        seen.add(low)
    return [spec_from_preset(vid, timeout_s=timeout_s) for vid in ids]


def cmd_review(args: argparse.Namespace) -> int:
    proj_path = Path(args.project_dir)
    if args.out:
        protected = [proj_path]
        if getattr(args, "profile", None):
            protected.append(Path(args.profile))
        _ensure_safe_output_path(Path(args.out), protected)
    max_workers = int(args.max_workers)
    timeout_s = float(args.timeout)
    if max_workers < 1:
        raise ValueError(f"--max-workers 必须 >= 1，收到：{max_workers}")
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError(f"--timeout 必须为正数，收到：{timeout_s}")
    snap = parse_eprj3_project(proj_path)
    prof = _load_rule_profile(args)
    dfm_report = run_dfm_checks(snap, prof)
    specs = _parse_vendor_specs(args.vendors, timeout_s=timeout_s)
    rev = run_multi_model_review(
        snap=snap,
        specs=specs,
        dfm_report=dfm_report,
        blind=args.blind,
        max_workers=max_workers,
    )
    payload = rev.to_dict()
    if args.out:
        op = Path(args.out)
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _print_json(payload)
    if rev.overall_verdict == "BLOCK":
        return 1
    if rev.overall_verdict == "INCOMPLETE":
        return 2
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    attempts = int(args.attempts)
    max_workers = int(args.max_workers)
    timeout_s = float(args.timeout)
    if attempts < 1:
        raise ValueError(f"--attempts 必须 >= 1，收到：{attempts}")
    if max_workers < 1:
        raise ValueError(f"--max-workers 必须 >= 1，收到：{max_workers}")
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError(f"--timeout 必须为正数，收到：{timeout_s}")
    case_dirs = [Path(c) for c in args.cases]
    for cdir in case_dirs:
        if not cdir.is_dir():
            raise FileNotFoundError(f"基准测试案例目录不存在：{cdir}")
    specs = _parse_vendor_specs(args.vendors, timeout_s=timeout_s)
    run_dir, summary = run_vendor_benchmark(
        case_dirs=case_dirs,
        specs=specs,
        out_root=Path(args.out_root),
        run_id=args.run_id,
        blind=args.blind,
        attempts=attempts,
        max_workers=max_workers,
    )
    out = {"run_dir": run_dir.as_posix(), **summary}
    _print_json(out)
    return 0 if summary.get("qualified_vendors", 0) > 0 else 1


def cmd_handoff(args: argparse.Namespace) -> int:
    proj_path = Path(args.project_dir)
    res = generate_handoff(
        project_dir=proj_path,
        out_dir=args.out_dir,
        mcu_designator=args.mcu,
        template=args.template,
        macro_prefix=args.prefix,
        include_bringup_kit=not args.no_bringup_kit,
        force_overwrite=args.force_overwrite,
    )
    _print_json(res.to_dict())
    return 0


def _parse_size_arg(raw_size: str | None) -> tuple[float | None, float | None]:
    if not raw_size:
        return None, None
    s = raw_size.lower().replace("×", "x").replace("*", "x").replace("mm", "").strip()
    parts = [p.strip() for p in s.split("x") if p.strip()]
    if len(parts) != 2:
        raise ValueError(f"--size 格式应为 宽x高（如 52x80），实际收到：{raw_size}")
    return float(parts[0]), float(parts[1])


def cmd_wish(args: argparse.Namespace) -> int:
    w, h = _parse_size_arg(args.size)
    res = run_wish(
        prompt=args.prompt,
        out_dir=args.out_dir,
        name=args.name,
        power_mode=args.power,
        wireless=args.wireless,
        interactions=args.interaction,
        skill_level=args.skill,
        width_mm=w,
        height_mm=h,
        holes=args.holes,
        budget_cny=args.budget,
        selected_option=args.select,
        spec_json=args.spec_json,
        force_overwrite=args.force_overwrite,
    )
    _print_json(res.to_dict())
    return 0


def cmd_scaffold(args: argparse.Namespace) -> int:
    w, h = _parse_size_arg(args.size)
    res = generate_scaffold(
        spec_path=args.spec,
        out_dir=args.out_dir,
        template=args.template,
        project_name=args.name,
        width_mm=w,
        height_mm=h,
        holes=args.holes,
        eda_exe=args.eda_exe,
        run_cli_validate=not args.skip_cli_validate,
        force_overwrite=args.force_overwrite,
    )
    _print_json(res.to_dict())
    return 0


def cmd_bom_pack(args: argparse.Namespace) -> int:
    res = generate_bom_pack(
        project_dir=args.project_dir,
        out_dir=args.out_dir,
        boards=int(args.boards),
        spare_mode=args.spare_mode,
        force_overwrite=args.force_overwrite,
    )
    _print_json(res.to_dict())
    return 0


def cmd_enclosure(args: argparse.Namespace) -> int:
    wall = float(args.wall)
    clearance = float(args.clearance)
    pcb_t = float(args.pcb_thickness)
    top_h = float(args.top_height)
    bot_h = float(args.bottom_height)
    for label, val, min_inclusive in (
        ("--wall", wall, False),
        ("--clearance", clearance, True),
        ("--pcb-thickness", pcb_t, False),
        ("--top-height", top_h, False),
        ("--bottom-height", bot_h, False),
    ):
        if not math.isfinite(val) or (val < 0 if min_inclusive else val <= 0):
            raise ValueError(f"{label} 参数非法：{val}")
    res = generate_enclosure(
        project_dir=args.project_dir,
        out_dir=args.out_dir,
        wall_mm=wall,
        clearance_mm=clearance,
        pcb_thickness_mm=pcb_t,
        top_cavity_mm=top_h,
        bottom_cavity_mm=bot_h,
        force_overwrite=args.force_overwrite,
    )
    _print_json(res.to_dict())
    return 0


def cmd_verify_gerber(args: argparse.Namespace) -> int:
    proj_dir = Path(args.project) if args.project else None
    if args.out:
        protected = [Path(args.gerber_path)]
        if proj_dir is not None:
            protected.append(proj_dir)
        if args.bom:
            protected.append(Path(args.bom))
        if args.cpl:
            protected.append(Path(args.cpl))
        _ensure_safe_output_path(Path(args.out), protected)
    rep = verify_gerber_package(
        gerber_path=args.gerber_path,
        project_dir=proj_dir,
        bom_path=args.bom,
        cpl_path=args.cpl,
        size_tol_mm=float(args.size_tol),
        drill_tol_mm=float(args.drill_tol),
    )
    payload = rep.to_dict()
    if args.out:
        op = Path(args.out)
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _print_json(payload)
    if rep.verdict == "BLOCK":
        return 1
    if rep.verdict == "INCOMPLETE":
        return 2
    return 0


def cmd_assert_netlist(args: argparse.Namespace) -> int:
    proj_dir = Path(args.project_dir)
    if args.out:
        _ensure_safe_output_path(Path(args.out), [proj_dir, Path(args.assertions)])
    rep = run_netlist_assertions(project_dir=proj_dir, assertions_path=args.assertions)
    payload = rep.to_dict()
    if args.out:
        op = Path(args.out)
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _print_json(payload)
    if rep.verdict == "BLOCK":
        return 1
    if rep.verdict == "INCOMPLETE":
        return 2
    return 0


def cmd_journey(args: argparse.Namespace) -> int:
    jp = Path(args.journey)
    if args.journey_action == "status":
        if not jp.is_file():
            raise FileNotFoundError(f"project_journey.json 不存在：{jp}")
        data = json.loads(jp.read_text(encoding="utf-8"))
        _print_json(data)
        return 0
    if args.journey_action == "confirm":
        if not args.stage:
            raise ValueError("journey confirm 必须提供 --stage (S1/S4/S5/S8)")
        updated = confirm_journey_stage(
            jp,
            args.stage,
            note=args.note or "",
            project_dir=args.project,
        )
        _print_json({"ok": True, "stage": updated})
        return 0
    raise ValueError(f"未知 journey 子命令：{args.journey_action}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gatepilot",
        description="LCEDA-GatePilot: 嘉立创 EDA 投板门禁、闭环改版、多模型评审与软硬协同工具",
    )
    parser.add_argument("--version", action="version", version=f"LCEDA-GatePilot {__version__}")
    parser.add_argument("--eda-exe", default=None, help="显式指定 lceda-pro / easyeda-pro 路径")

    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="探测本地嘉立创 EDA CLI 版本与桥接状态")
    p_doc.set_defaults(func=cmd_doctor)

    p_val = sub.add_parser("validate", help="调用 lceda-pro format validate 严格校验工程/文件")
    p_val.add_argument("project_dir", help=".eprj3 工程目录或单个源码文件")
    p_val.add_argument("--lenient", action="store_true", help="将旧文件缺少字段降级为警告")
    p_val.set_defaults(func=cmd_validate)

    p_ins = sub.add_parser("inspect", help="解析 .eprj3 工程为结构化 JSON 快照")
    p_ins.add_argument("project_dir", help=".eprj3 工程目录")
    p_ins.add_argument("--out", default=None, help="导出完整 ProjectSnapshot JSON 文件路径")
    p_ins.set_defaults(func=cmd_inspect)

    p_chk = sub.add_parser("check", help="运行 G1-G5 确定性扩展 DFM 门禁检查")
    p_chk.add_argument("project_dir", help=".eprj3 工程目录")
    p_chk.add_argument("--profile", default=None, help="可选 RuleProfile JSON 配置文件")
    p_chk.add_argument("--out", default=None, help="导出 DFM 报告 JSON")
    p_chk.set_defaults(func=cmd_check)

    p_fix = sub.add_parser("fix", help="安全闭环改版修复至独立副本并输出回归对比")
    p_fix.add_argument("project_dir", help="原 .eprj3 工程目录（只读）")
    p_fix.add_argument("--out-dir", required=True, help="隔离输出目录")
    p_fix.add_argument("--bom-map", default=None, help="立创 C 编号补全映射 JSON")
    p_fix.add_argument("--profile", default=None, help="可选 RuleProfile JSON 配置文件")
    p_fix.add_argument("--report", default=None, help="导出 RegressionDiff JSON 路径")
    p_fix.add_argument("--allow-doc-layer", action="store_true", help="允许无安全空间时迁移丝印至 DOCUMENT(13)")
    p_fix.add_argument("--force-overwrite", action="store_true", help="强制覆盖非空输出目录")
    p_fix.add_argument("--skip-cli-validate", action="store_true", help="显式跳过 lceda-pro format validate 调用")
    p_fix.set_defaults(func=cmd_fix)

    p_ven = sub.add_parser("vendors", help="列出全部内置大模型与本地 Agent 厂商预设")
    p_ven.set_defaults(func=cmd_vendors)

    p_rev = sub.add_parser("review", help="并发调用多模型执行独立硬件评审并输出仲裁结论")
    p_rev.add_argument("project_dir", help=".eprj3 工程目录")
    p_rev.add_argument("--vendors", required=True, help="逗号分隔的厂商预设 ID，如 codex_sol,devin_opus")
    p_rev.add_argument("--blind", action="store_true", help="隐去确定性 DFM 结论，纯盲评")
    p_rev.add_argument("--profile", default=None, help="可选 RuleProfile JSON 配置文件")
    p_rev.add_argument("--out", default=None, help="导出 MultiModelReviewReport JSON 路径")
    p_rev.add_argument("--max-workers", type=int, default=4, help="最大并发数")
    p_rev.add_argument("--timeout", type=float, default=180.0, help="单厂商超时秒数")
    p_rev.set_defaults(func=cmd_review)

    p_bch = sub.add_parser("bench", help="在同一工具版本与测试集上执行多厂商可复现评测并存档 manifest")
    p_bch.add_argument("--cases", nargs="+", required=True, help="一个或多个 .eprj3 案例目录")
    p_bch.add_argument("--vendors", required=True, help="逗号分隔的厂商预设 ID")
    p_bch.add_argument("--out-root", default="benchmarks", help="评测归档根目录")
    p_bch.add_argument("--run-id", default=None, help="自定义运行 ID")
    p_bch.add_argument("--attempts", type=int, default=1, help="每案例尝试次数")
    p_bch.add_argument("--blind", action="store_true", help="盲评模式（不向模型透露 DFM 结论）")
    p_bch.add_argument("--max-workers", type=int, default=2, help="厂商并发数")
    p_bch.add_argument("--timeout", type=float, default=240.0, help="单次调用超时秒数")
    p_bch.set_defaults(func=cmd_bench)

    p_hnd = sub.add_parser("handoff", help="依据 PCB PAD_NET 真值生成零漂移 C 头文件、自检骨架与 100%% BOM 分步焊接清单")
    p_hnd.add_argument("project_dir", help=".eprj3 工程目录")
    p_hnd.add_argument("--out-dir", required=True, help="隔离输出目录（不得位于工程目录内部）")
    p_hnd.add_argument("--mcu", default=None, help="指定 MCU 位号，默认按引脚库自动匹配")
    p_hnd.add_argument("--template", default="esp-idf", choices=ALLOWED_TEMPLATES, help="固件引脚头文件模板")
    p_hnd.add_argument("--prefix", default="BOARD", help="C 宏定义统一前缀")
    p_hnd.add_argument("--no-bringup-kit", action="store_true", help="仅输出 board_pins.h 与焊接表，跳过自检固件与排错指南")
    p_hnd.add_argument("--force-overwrite", action="store_true", help="允许覆盖非空的非 GatePilot 输出目录")
    p_hnd.set_defaults(func=cmd_handoff)

    p_wsh = sub.add_parser("wish", help="S0-S2 许愿式需求澄清、小白白话方案对比与关键器件预选")
    p_wsh.add_argument("--prompt", default="", help="一句话描述你想做的硬件作品")
    p_wsh.add_argument("--out-dir", required=True, help="隔离工作区输出目录")
    p_wsh.add_argument("--name", default=None, help="工程名称")
    p_wsh.add_argument("--power", default=None, choices=ALLOWED_POWER_MODES, help="供电方式")
    p_wsh.add_argument("--wireless", default=None, choices=ALLOWED_WIRELESS_MODES, help="无线能力")
    p_wsh.add_argument("--interaction", default=None, help="逗号分隔交互方式，如 screen,voice,button,led")
    p_wsh.add_argument("--skill", default=None, choices=ALLOWED_SKILL_LEVELS, help="焊接/SMT 能力")
    p_wsh.add_argument("--size", default=None, help="目标 PCB 尺寸，例如 52x80")
    p_wsh.add_argument("--holes", default=None, choices=list(HOLE_SPECS_MM.keys()), help="外壳固定孔规格")
    p_wsh.add_argument("--budget", type=float, default=None, help="预算上限（元）")
    p_wsh.add_argument("--select", default=None, choices=ALLOWED_OPTIONS, help="显式拍板方案：economy/balanced/compact")
    p_wsh.add_argument("--spec-json", default=None, help="已有 design_spec.json 路径（增量更新）")
    p_wsh.add_argument("--force-overwrite", action="store_true", help="强制覆盖非空输出目录")
    p_wsh.set_defaults(func=cmd_wish)

    p_scf = sub.add_parser("scaffold", help="S3 生成参数化且通过 format validate 的 .eprj3 起步工程与原理图蓝图")
    p_scf.add_argument("--spec", default=None, help="S0-S2 生成的 design_spec.json 路径")
    p_scf.add_argument("--out-dir", required=True, help="隔离输出目录")
    p_scf.add_argument("--template", default=None, choices=list(TEMPLATE_CASE_MAP.keys()), help="显式指定基座模板")
    p_scf.add_argument("--name", default=None, help="覆盖工程名称")
    p_scf.add_argument("--size", default=None, help="覆盖板框尺寸（mm），例如 56x82")
    p_scf.add_argument("--holes", default=None, choices=list(HOLE_SPECS_MM.keys()), help="覆盖安装孔规格")
    p_scf.add_argument("--force-overwrite", action="store_true", help="强制覆盖非空输出目录")
    p_scf.add_argument("--skip-cli-validate", action="store_true", help="显式跳过 lceda-pro format validate 校验")
    p_scf.set_defaults(func=cmd_scaffold)

    p_bom = sub.add_parser("bom-pack", help="S5 生成带新手防弹飞备件冗余的立创 BOM、配件表与打样参数卡")
    p_bom.add_argument("project_dir", help=".eprj3 工程目录")
    p_bom.add_argument("--out-dir", required=True, help="隔离输出目录")
    p_bom.add_argument("--boards", type=int, default=1, help="计划制作套数")
    p_bom.add_argument("--spare-mode", default="beginner", choices=ALLOWED_SPARE_MODES, help="备件冗余档位")
    p_bom.add_argument("--force-overwrite", action="store_true", help="强制覆盖非空输出目录")
    p_bom.set_defaults(func=cmd_bom_pack)

    p_enc = sub.add_parser("enclosure", help="S6 读取真实 .epcb2 板框、孔位与边缘按键直出参数化 3D .scad 外壳")
    p_enc.add_argument("project_dir", help=".eprj3 工程目录")
    p_enc.add_argument("--out-dir", required=True, help="隔离输出目录")
    p_enc.add_argument("--wall", type=float, default=2.0, help="外壳壁厚 (mm)")
    p_enc.add_argument("--clearance", type=float, default=0.25, help="单边装配公差 (mm)")
    p_enc.add_argument("--pcb-thickness", type=float, default=1.6, help="PCB 板厚 (mm)")
    p_enc.add_argument("--top-height", type=float, default=10.0, help="PCB 顶面净空高度 (mm)")
    p_enc.add_argument("--bottom-height", type=float, default=5.0, help="PCB 底面净空高度 (mm)")
    p_enc.add_argument("--force-overwrite", action="store_true", help="强制覆盖非空输出目录")
    p_enc.set_defaults(func=cmd_enclosure)

    p_gbr = sub.add_parser("verify-gerber", help="独立于 EDA 校验 Gerber ZIP/目录、钻孔子集去重、板框尺寸与 BOM/CPL")
    p_gbr.add_argument("gerber_path", help="Gerber .zip 文件或目录路径")
    p_gbr.add_argument("--project", default=None, help="可选 .eprj3 工程目录（用于交叉核对层数/尺寸/钻孔）")
    p_gbr.add_argument("--bom", default=None, help="可选导出 BOM 文件（兼容 UTF-16 LE Tab 与 UTF-8 CSV）")
    p_gbr.add_argument("--cpl", default=None, help="可选导出 CPL 坐标文件")
    p_gbr.add_argument("--size-tol", type=float, default=0.35, help="板框交叉核对容差 (mm)")
    p_gbr.add_argument("--drill-tol", type=float, default=0.02, help="钻孔子集匹配容差 (mm)")
    p_gbr.add_argument("--out", default=None, help="导出校验报告 JSON 路径")
    p_gbr.set_defaults(func=cmd_verify_gerber)

    p_net = sub.add_parser("assert-netlist", help="基于 PCB PAD_NET 执行正反网表断言与 SCH/PCB 对账")
    p_net.add_argument("project_dir", help=".eprj3 工程目录")
    p_net.add_argument("--assertions", required=True, help="网表断言 JSON 文件路径")
    p_net.add_argument("--out", default=None, help="导出断言报告 JSON 路径")
    p_net.set_defaults(func=cmd_assert_netlist)

    p_jrn = sub.add_parser("journey", help="查看或确认 project_journey.json 人机闸门状态")
    p_jrn.add_argument("journey_action", choices=["status", "confirm"], help="操作类型")
    p_jrn.add_argument("--journey", required=True, help="project_journey.json 路径")
    p_jrn.add_argument("--stage", default=None, help="要确认的阶段 ID (S1/S4/S5/S8)")
    p_jrn.add_argument("--project", default=None, help="关联 .eprj3 工程目录（用于写入/核对 source_sha256 指纹）")
    p_jrn.add_argument("--note", default="", help="附加人类确认备注")
    p_jrn.set_defaults(func=cmd_journey)

    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        return int(args.func(args))
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 3
        if code == 0:
            return 0
        _print_json({"ok": False, "error_type": "ArgumentError", "error": f"CLI 参数解析失败 (exit={code})"})
        return 3
    except Exception as exc:
        _print_json({"ok": False, "error_type": type(exc).__name__, "error": str(exc)})
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
