"""Command-line entry point for LCEDA-GatePilot."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .eda_bridge import EdaBridge, EdaBridgeError
from .eprj3_parser import parse_eprj3_project


def _print_json(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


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
        return 1
    try:
        help_info = bridge.get_help_header()
        doc_info = bridge.doctor()
        result.update({"ok": True, "cli_help": help_info, "doctor": doc_info})
        _print_json(result)
        return 0
    except EdaBridgeError as exc:
        result.update({"ok": False, "error": str(exc)})
        _print_json(result)
        return 1


def cmd_validate(args: argparse.Namespace) -> int:
    bridge = EdaBridge(exe_path=args.eda_exe)
    target = Path(args.project_dir)
    if not target.exists():
        print(f"路径不存在：{target}", file=sys.stderr)
        return 2
    try:
        reports = (
            [bridge.validate_file(target, lenient=args.lenient)]
            if target.is_file()
            else bridge.validate_project(target, lenient=args.lenient)
        )
    except EdaBridgeError as exc:
        print(f"CLI 校验失败：{exc}", file=sys.stderr)
        return 2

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
    snap = parse_eprj3_project(args.project_dir)
    if args.out:
        out_p = Path(args.out)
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
        "unknown_record_counts": snap.unknown_record_counts,
        "replay_warnings": len(snap.replay_warnings),
        "replay_conflicts": len(snap.replay_conflicts),
    }
    _print_json(summary)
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

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
