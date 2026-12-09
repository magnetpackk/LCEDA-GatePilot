"""Command-line entry point for LCEDA-GatePilot."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .autofix import run_autofix
from .bom_pack import ALLOWED_SPARE_MODES, generate_bom_pack
from .dfm_engine import RuleProfile, run_dfm_checks
from .eda_bridge import EdaBridge, EdaBridgeError
from .enclosure import generate_enclosure
from .eprj3_parser import parse_eprj3_project
from .handoff import ALLOWED_TEMPLATES, generate_handoff
from .llm_providers import VENDOR_PRESETS, spec_from_preset
from .reviewer import run_multi_model_review, run_vendor_benchmark
from .scaffold import HOLE_SPECS_MM, TEMPLATE_CASE_MAP, generate_scaffold
from .wish import ALLOWED_OPTIONS, ALLOWED_POWER_MODES, ALLOWED_SKILL_LEVELS, ALLOWED_WIRELESS_MODES, run_wish


def _print_json(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _ensure_safe_output_file(out_file: Path, project_dir: Path) -> None:
    rp = out_file.resolve()
    pd = project_dir.resolve()
    if rp.is_relative_to(pd):
        raise ValueError(f"输出报告文件 ({rp}) 不得写入原工程目录 ({pd}) 内部")


def _load_rule_profile(args: argparse.Namespace) -> RuleProfile:
    if not getattr(args, "profile", None):
        return RuleProfile()
    raw = json.loads(Path(args.profile).read_text(encoding="utf-8"))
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
    prof = RuleProfile(
        name=str(raw.get("name", "custom_profile")),
        default_solder_mask_exp_mm=float(raw.get("default_solder_mask_exp_mm", 0.0508)),
        silk_tangency_tol_mm=float(raw.get("silk_tangency_tol_mm", 0.005)),
        via_to_mask_block_mm=float(raw.get("via_to_mask_block_mm", 0.08)),
        via_to_mask_warn_mm=float(raw.get("via_to_mask_warn_mm", 0.12)),
        npth_copper_block_mm=float(raw.get("npth_copper_block_mm", 0.20)),
        npth_copper_warn_mm=float(raw.get("npth_copper_warn_mm", 0.25)),
        rf_keepout_ignore_nets=tuple(raw.get("rf_keepout_ignore_nets", ())),
        rf_keepout_ignore_components=tuple(raw.get("rf_keepout_ignore_components", ())),
        bom_allow_missing_prefixes=tuple(raw.get("bom_allow_missing_prefixes", RuleProfile.bom_allow_missing_prefixes)),
        bom_allow_missing_keywords=tuple(raw.get("bom_allow_missing_keywords", RuleProfile.bom_allow_missing_keywords)),
    )
    prof.validate()
    return prof


def cmd_doctor(args: argparse.Namespace) -> int:
    bridge = EdaBridge(exe_path=args.eda_exe)
    result: dict[str, object] = {
        "gatepilot_version": __version__,
        "executable": bridge.exe_path.as_posix() if bridge.exe_path else None,
    }
    if not bridge.exe_path:
        result["ok"] = False
        result["error"] = "未找到嘉立创 EDA 专业版可执行文件 (lceda-pro / easyeda-pro)"
        _print_json(result)
        return 3
    help_info = bridge.get_help_header()
    doc_info = bridge.doctor()
    result.update({"ok": True, "cli_help": help_info, "doctor": doc_info})
    _print_json(result)
    return 0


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
    payload = {
        "ok": all(r.ok for r in reports) and len(reports) > 0,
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
    return 0 if payload["ok"] else 1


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
    snap = parse_eprj3_project(proj_path)
    prof = _load_rule_profile(args)
    report = run_dfm_checks(snap, prof)
    if args.out:
        out_p = Path(args.out)
        _ensure_safe_output_file(out_p, proj_path)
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
        _ensure_safe_output_file(Path(args.report), proj_path)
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
    return [spec_from_preset(vid, timeout_s=timeout_s) for vid in ids]


def cmd_review(args: argparse.Namespace) -> int:
    proj_path = Path(args.project_dir)
    if args.out:
        _ensure_safe_output_file(Path(args.out), proj_path)
    snap = parse_eprj3_project(proj_path)
    prof = _load_rule_profile(args)
    dfm_report = run_dfm_checks(snap, prof)
    specs = _parse_vendor_specs(args.vendors, timeout_s=float(args.timeout))
    rev = run_multi_model_review(
        snap=snap,
        specs=specs,
        dfm_report=dfm_report,
        blind=args.blind,
        max_workers=int(args.max_workers),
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
    case_dirs = [Path(c) for c in args.cases]
    for cdir in case_dirs:
        if not cdir.is_dir():
            raise FileNotFoundError(f"基准测试案例目录不存在：{cdir}")
    specs = _parse_vendor_specs(args.vendors, timeout_s=float(args.timeout))
    run_dir, summary = run_vendor_benchmark(
        case_dirs=case_dirs,
        specs=specs,
        out_root=Path(args.out_root),
        run_id=args.run_id,
        blind=args.blind,
        attempts=int(args.attempts),
        max_workers=int(args.max_workers),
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
    res = generate_enclosure(
        project_dir=args.project_dir,
        out_dir=args.out_dir,
        wall_mm=float(args.wall),
        clearance_mm=float(args.clearance),
        pcb_thickness_mm=float(args.pcb_thickness),
        top_cavity_mm=float(args.top_height),
        bottom_cavity_mm=float(args.bottom_height),
        force_overwrite=args.force_overwrite,
    )
    _print_json(res.to_dict())
    return 0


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

    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ValueError, FileNotFoundError, RuntimeError, EdaBridgeError, json.JSONDecodeError) as exc:
        _print_json({"ok": False, "error_type": type(exc).__name__, "error": str(exc)})
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
