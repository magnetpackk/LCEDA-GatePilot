"""Positive/negative netlist assertion engine and SCH/PCB reconciliation."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .eprj3_parser import parse_eprj3_project
from .models import ComponentInfo, ProjectSnapshot

ALLOWED_ASSERTION_KEYS = frozenset({"must_connect", "must_not_connect", "must_be_open", "pad_net_equals", "description"})


@dataclass
class AssertionResultItem:
    kind: str  # must_connect | must_not_connect | must_be_open | pad_net_equals | pad_integrity | sch_pcb_reconcile
    status: str  # PASS | FAIL | WARN
    target: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class SchPcbReconcileSummary:
    pcb_component_count: int
    sch_component_count: int
    matched_count: int
    only_in_pcb: list[str] = field(default_factory=list)
    only_in_sch: list[str] = field(default_factory=list)
    duplicate_pcb_designators: list[str] = field(default_factory=list)
    attribute_mismatches: list[dict[str, str]] = field(default_factory=list)
    scope_note: str = "本对账覆盖器件位号集合及 supplier_part/manufacturer_part/value/dnp 属性，不等价于原理图引脚级网表全匹配。"


@dataclass
class NetlistAssertReport:
    project_name: str
    project_tree_sha256: str
    assertions_path: str
    verdict: str  # PASS | CONDITIONAL_PASS | BLOCK | INCOMPLETE
    total_assertions: int
    passed_assertions: int
    failed_assertions: int
    negative_assertions: int = 0
    unresolved_references: int = 0
    conflicting_pads: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    results: list[AssertionResultItem] = field(default_factory=list)
    sch_pcb_reconcile: SchPcbReconcileSummary | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_name": self.project_name,
            "project_tree_sha256": self.project_tree_sha256,
            "assertions_path": self.assertions_path,
            "verdict": self.verdict,
            "total_assertions": self.total_assertions,
            "passed_assertions": self.passed_assertions,
            "failed_assertions": self.failed_assertions,
            "negative_assertions": self.negative_assertions,
            "unresolved_references": self.unresolved_references,
            "conflicting_pads": self.conflicting_pads,
            "warnings": self.warnings,
            "results": [asdict(r) for r in self.results],
            "sch_pcb_reconcile": asdict(self.sch_pcb_reconcile) if self.sch_pcb_reconcile else None,
        }


def _build_pad_net_index(
    snap: ProjectSnapshot,
) -> tuple[dict[tuple[str, str], set[str]], set[str], list[str], list[dict[str, Any]]]:
    pad_nets: dict[tuple[str, str], set[str]] = {}
    all_nets: set[str] = set()
    seen_designators: dict[str, int] = {}

    for comp in snap.components:
        des = (comp.designator or "").strip().upper()
        if not des:
            continue
        seen_designators[des] = seen_designators.get(des, 0) + 1
        for pad in comp.pads:
            key = (des, (pad.num or "").strip().upper())
            net = (pad.net or "").strip()
            pad_nets.setdefault(key, set()).add(net)
            if net:
                all_nets.add(net)

    duplicates = sorted(d for d, cnt in seen_designators.items() if cnt > 1)
    conflicts: list[dict[str, Any]] = []
    for (des, pin), raw_set in sorted(pad_nets.items()):
        non_empty = sorted(n for n in raw_set if n)
        if len(non_empty) > 1:
            conflicts.append({"pad": f"{des}.{pin}", "nets": non_empty})
    return pad_nets, all_nets, duplicates, conflicts


def _resolve_endpoint(
    token: Any,
    pad_nets: dict[tuple[str, str], set[str]],
    all_nets: set[str],
) -> tuple[str, set[str], set[str], str, str | None]:
    """Return (kind, non_empty_nets, raw_nets, canonical_id, error_message)."""
    if not isinstance(token, str) or not token.strip():
        return "INVALID", set(), set(), "", "端点必须为非空字符串"
    raw = token.strip()

    if raw.lower().startswith("net:"):
        net_name = raw[4:].strip()
        if not net_name:
            return "NET", set(), set(), "", "net: 前缀后缺少网络名"
        if net_name in all_nets:
            return "NET", {net_name}, {net_name}, f"NET:{net_name}", None
        ci_matches = sorted(existing for existing in all_nets if existing.upper() == net_name.upper())
        if len(ci_matches) == 1:
            return "NET", {ci_matches[0]}, {ci_matches[0]}, f"NET:{ci_matches[0]}", None
        if len(ci_matches) > 1:
            return "NET", set(), set(), "", f"网络名 {net_name} 存在大小写歧义：{ci_matches}，请使用精确大小写"
        return "NET", set(), set(), "", f"工程 PCB 中未找到网络 {net_name}（可能发生短路合并或拼写错误）"

    if raw.lower().startswith("pad:"):
        pad_spec = raw[4:].strip()
        if "." not in pad_spec:
            return "PAD", set(), set(), "", f"pad: 端点格式应为 pad:REF.PIN，收到：{raw}"
        ref, pin = pad_spec.split(".", 1)
        key = (ref.strip().upper(), pin.strip().upper())
        if key not in pad_nets:
            return "PAD", set(), set(), "", f"工程 PCB 中不存在焊盘 {pad_spec}"
        raw_set = set(pad_nets[key])
        return "PAD", {n for n in raw_set if n}, raw_set, f"PAD:{key[0]}.{key[1]}", None

    # Exact / case-insensitive net match takes precedence over '.' split so nets like "3.3V" work cleanly.
    if raw in all_nets:
        return "NET", {raw}, {raw}, f"NET:{raw}", None
    ci_matches = sorted(existing for existing in all_nets if existing.upper() == raw.upper())
    if len(ci_matches) == 1:
        return "NET", {ci_matches[0]}, {ci_matches[0]}, f"NET:{ci_matches[0]}", None
    if len(ci_matches) > 1:
        return "NET", set(), set(), "", f"网络名 {raw} 存在大小写歧义：{ci_matches}，请使用精确大小写"

    if "." in raw:
        ref, pin = raw.split(".", 1)
        key = (ref.strip().upper(), pin.strip().upper())
        if key not in pad_nets:
            return "PAD", set(), set(), "", f"工程 PCB 中不存在焊盘 {raw}（也未匹配到同名网络）"
        raw_set = set(pad_nets[key])
        return "PAD", {n for n in raw_set if n}, raw_set, f"PAD:{key[0]}.{key[1]}", None

    return "NET", set(), set(), "", f"工程 PCB 中未找到网络 {raw}（可能发生短路合并或拼写错误）"


def reconcile_sch_pcb(snap: ProjectSnapshot) -> SchPcbReconcileSummary:
    """Compare active designators and component attributes between schematic and PCB."""
    pcb_by_des: dict[str, ComponentInfo] = {}
    dup_pcb: list[str] = []
    for c in snap.components:
        des = (c.designator or "").strip().upper()
        if not des:
            continue
        if des in pcb_by_des:
            dup_pcb.append(des)
        pcb_by_des[des] = c

    sch_groups: dict[str, list[Any]] = {}
    for c in snap.sch_components:
        des = (c.designator or "").strip().upper()
        if des:
            sch_groups.setdefault(des, []).append(c)

    pcb_keys = set(pcb_by_des)
    sch_keys = set(sch_groups)
    common = sorted(pcb_keys & sch_keys)
    mismatches: list[dict[str, str]] = []

    for k in common:
        pc = pcb_by_des[k]
        sc_list = sch_groups[k]
        # Aggregate non-empty values across multi-part schematic units (e.g., U1A/U1B)
        sch_sp = next(((s.supplier_part or "").strip() for s in sc_list if (s.supplier_part or "").strip()), "")
        sch_mpn = next(((s.manufacturer_part or "").strip() for s in sc_list if (s.manufacturer_part or "").strip()), "")
        sch_val = next(((s.value or "").strip() for s in sc_list if (s.value or "").strip()), "")
        sch_dnp = any(bool(s.dnp) for s in sc_list)

        pcb_sp = (pc.supplier_part or "").strip()
        if pcb_sp and sch_sp and pcb_sp.upper() != sch_sp.upper():
            mismatches.append({"designator": k, "field": "supplier_part", "pcb": pcb_sp, "sch": sch_sp})
        elif (bool(pcb_sp) != bool(sch_sp)) and not pc.dnp and not sch_dnp:
            mismatches.append({"designator": k, "field": "supplier_part", "pcb": pcb_sp or "<EMPTY>", "sch": sch_sp or "<EMPTY>"})

        pcb_mpn = (pc.manufacturer_part or "").strip()
        if pcb_mpn and sch_mpn and pcb_mpn.upper() != sch_mpn.upper():
            mismatches.append({"designator": k, "field": "manufacturer_part", "pcb": pcb_mpn, "sch": sch_mpn})

        pcb_val = (pc.value or "").strip()
        if pcb_val and sch_val and pcb_val.upper() != sch_val.upper():
            mismatches.append({"designator": k, "field": "value", "pcb": pcb_val, "sch": sch_val})

        if bool(pc.dnp) != sch_dnp:
            mismatches.append({"designator": k, "field": "dnp", "pcb": str(pc.dnp), "sch": str(sch_dnp)})

    return SchPcbReconcileSummary(
        pcb_component_count=len(snap.components),
        sch_component_count=len(sch_groups),
        matched_count=len(common),
        only_in_pcb=sorted(pcb_keys - sch_keys),
        only_in_sch=sorted(sch_keys - pcb_keys),
        duplicate_pcb_designators=sorted(set(dup_pcb)),
        attribute_mismatches=mismatches,
    )


def _validate_assertion_schema(spec: dict[str, Any]) -> None:
    unknown = set(spec.keys()) - ALLOWED_ASSERTION_KEYS
    if unknown:
        raise ValueError(f"网表断言文件包含未知字段（可能拼写错误）：{sorted(unknown)}")
    for list_key in ("must_connect", "must_not_connect"):
        if list_key in spec and spec[list_key] is not None:
            val = spec[list_key]
            if not isinstance(val, list):
                raise ValueError(f"网表断言字段 {list_key} 必须为列表")
            for idx, group in enumerate(val):
                if not isinstance(group, list) or not all(isinstance(ep, str) for ep in group):
                    raise ValueError(f"网表断言字段 {list_key}[{idx}] 必须为字符串列表")
    if "must_be_open" in spec and spec["must_be_open"] is not None:
        val = spec["must_be_open"]
        if not isinstance(val, list) or not all(isinstance(item, str) for item in val):
            raise ValueError("网表断言字段 must_be_open 必须为字符串列表")
    if "pad_net_equals" in spec and spec["pad_net_equals"] is not None:
        val = spec["pad_net_equals"]
        if not isinstance(val, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in val.items()):
            raise ValueError("网表断言字段 pad_net_equals 必须为字符串键值对对象 (dict[str, str])")


def run_netlist_assertions(
    project_dir: str | Path,
    assertions_path: str | Path,
) -> NetlistAssertReport:
    """Run positive/negative netlist assertions and SCH/PCB reconciliation on an .eprj3 project."""
    snap = parse_eprj3_project(project_dir)
    ap = Path(assertions_path)
    if not ap.is_file():
        raise FileNotFoundError(f"网表断言文件不存在：{ap}")
    spec = json.loads(ap.read_text(encoding="utf-8-sig"))
    if not isinstance(spec, dict):
        raise ValueError("网表断言文件顶层必须为 JSON 对象")
    _validate_assertion_schema(spec)

    if snap.parse_errors or snap.replay_conflicts:
        return NetlistAssertReport(
            project_name=snap.project_name,
            project_tree_sha256=snap.project_tree_sha256,
            assertions_path=ap.resolve().as_posix(),
            verdict="INCOMPLETE",
            total_assertions=0,
            passed_assertions=0,
            failed_assertions=0,
            warnings=[
                f"源工程解析存在错误或 V3 票据冲突，无法信任网表真值：{snap.parse_errors or snap.replay_conflicts}"
            ],
            results=[],
            sch_pcb_reconcile=reconcile_sch_pcb(snap),
        )

    must_connect = spec.get("must_connect") or []
    must_not_connect = spec.get("must_not_connect") or []
    must_be_open = spec.get("must_be_open") or []
    pad_net_equals = spec.get("pad_net_equals") or {}

    if not any([must_connect, must_not_connect, must_be_open, pad_net_equals]):
        return NetlistAssertReport(
            project_name=snap.project_name,
            project_tree_sha256=snap.project_tree_sha256,
            assertions_path=ap.resolve().as_posix(),
            verdict="INCOMPLETE",
            total_assertions=0,
            passed_assertions=0,
            failed_assertions=0,
            warnings=["断言文件四类检查均为空（空断言默认通过属于假验证，已按 INCOMPLETE 拦截）。"],
            results=[],
            sch_pcb_reconcile=reconcile_sch_pcb(snap),
        )

    pad_nets, all_nets, dup_designators, conflicting_pads = _build_pad_net_index(snap)
    results: list[AssertionResultItem] = []
    warnings: list[str] = []
    unresolved_refs = 0

    for cp in conflicting_pads:
        results.append(
            AssertionResultItem(
                "pad_integrity",
                "FAIL",
                cp["pad"],
                f"同一物理引脚号绑定了多个互斥网络：{cp['nets']}（可能存在封装编号冲突或重复位号覆盖）",
                cp,
            )
        )
    if dup_designators:
        results.append(
            AssertionResultItem(
                "pad_integrity",
                "FAIL",
                ",".join(dup_designators),
                f"PCB 存在重复器件位号：{dup_designators}",
                {"duplicates": dup_designators},
            )
        )

    if not must_not_connect:
        warnings.append("缺少反向防短路断言（must_not_connect），未证明关键电源/信号之间不存在意外桥接。")

    for group in must_connect:
        if not isinstance(group, list) or len(group) < 2:
            results.append(AssertionResultItem("must_connect", "FAIL", str(group), "must_connect 每组至少需要 2 个端点"))
            continue
        resolved_sets: list[set[str]] = []
        resolved_cids: list[str] = []
        missing_errs: list[str] = []
        for ep in group:
            kind, nets, raw_set, cid, err = _resolve_endpoint(ep, pad_nets, all_nets)
            if err:
                missing_errs.append(err)
                unresolved_refs += 1
            elif not nets:
                missing_errs.append(f"端点 {ep} 为悬空未连接网络")
            elif kind == "PAD" and ("" in raw_set or len(nets) > 1):
                missing_errs.append(f"多焊盘引脚 {ep} 内部连接不一致：{sorted(raw_set)}")
            resolved_sets.append(nets)
            if cid:
                resolved_cids.append(cid)
        target_label = " <-> ".join(str(x) for x in group)
        if not missing_errs and len(set(resolved_cids)) < 2:
            missing_errs.append("must_connect 至少需要 2 个不同的物理焊盘或网络实体（禁止同实体自连）")
        if missing_errs:
            results.append(
                AssertionResultItem(
                    "must_connect",
                    "FAIL",
                    target_label,
                    "；".join(missing_errs),
                    {"endpoints": group},
                )
            )
            continue
        common = set.intersection(*resolved_sets)
        if common:
            results.append(
                AssertionResultItem(
                    "must_connect",
                    "PASS",
                    target_label,
                    f"同属网络 {sorted(common)}",
                    {"nets": sorted(common)},
                )
            )
        else:
            results.append(
                AssertionResultItem(
                    "must_connect",
                    "FAIL",
                    target_label,
                    f"端点网络不一致，未连接在一起：{[sorted(s) for s in resolved_sets]}",
                    {"endpoint_nets": [sorted(s) for s in resolved_sets]},
                )
            )

    net_pair_only_count = 0
    for pair in must_not_connect:
        if not isinstance(pair, list) or len(pair) != 2:
            results.append(AssertionResultItem("must_not_connect", "FAIL", str(pair), "must_not_connect 每组必须为 2 个端点/网络"))
            continue
        a_raw, b_raw = pair[0], pair[1]
        a_tok = str(a_raw).strip() if isinstance(a_raw, str) else repr(a_raw)
        b_tok = str(b_raw).strip() if isinstance(b_raw, str) else repr(b_raw)
        ka, nets_a, raw_a, cid_a, err_a = _resolve_endpoint(a_raw, pad_nets, all_nets)
        kb, nets_b, raw_b, cid_b, err_b = _resolve_endpoint(b_raw, pad_nets, all_nets)
        target_label = f"{a_tok} != {b_tok}"

        if err_a or err_b:
            if err_a:
                unresolved_refs += 1
            if err_b:
                unresolved_refs += 1
            results.append(
                AssertionResultItem(
                    "must_not_connect",
                    "FAIL",
                    target_label,
                    "; ".join(e for e in (err_a, err_b) if e),
                )
            )
            continue
        if cid_a == cid_b:
            results.append(
                AssertionResultItem("must_not_connect", "FAIL", target_label, "左右端点解析为同一实体，构成无效自对比")
            )
            continue
        nc_or_mixed: list[str] = []
        for ep_tok, k_ep, ep_nets, ep_raw in ((a_tok, ka, nets_a, raw_a), (b_tok, kb, nets_b, raw_b)):
            if not ep_nets:
                nc_or_mixed.append(f"端点 {ep_tok} 为悬空 NC（无网络连接），不可用 must_not_connect 空真放行（悬空请用 must_be_open）")
            elif k_ep == "PAD" and ("" in ep_raw or len(ep_nets) > 1):
                nc_or_mixed.append(f"多焊盘引脚 {ep_tok} 内部网络连接不一致：{sorted(ep_raw)}")
        if nc_or_mixed:
            results.append(
                AssertionResultItem("must_not_connect", "FAIL", target_label, "；".join(nc_or_mixed))
            )
            continue
        overlap = nets_a & nets_b
        if overlap:
            results.append(
                AssertionResultItem(
                    "must_not_connect",
                    "FAIL",
                    target_label,
                    f"检测到禁止短接！共同网络：{sorted(overlap)}",
                    {"overlap_nets": sorted(overlap)},
                )
            )
        else:
            if ka == "NET" and kb == "NET":
                net_pair_only_count += 1
            results.append(
                AssertionResultItem(
                    "must_not_connect",
                    "PASS",
                    target_label,
                    "逻辑网络隔离无短接" if (ka == "NET" and kb == "NET") else "PAD_NET 逻辑网表隔离（未检测到同名网络短接）",
                    {"left_nets": sorted(nets_a), "right_nets": sorted(nets_b)},
                )
            )

    if net_pair_only_count > 0:
        warnings.append(
            f"有 {net_pair_only_count} 条 must_not_connect 仅使用了纯网络名对比；建议关键电源同时绑定物理焊盘 REF.PIN（如 U1.18 != U1.17）。"
        )

    for ep in must_be_open:
        if not isinstance(ep, str) or not ep.strip():
            results.append(AssertionResultItem("must_be_open", "FAIL", repr(ep), "must_be_open 端点必须为非空 REF.PIN"))
            unresolved_refs += 1
            continue
        ep_s = ep.strip()
        kind, nets, _, _, err = _resolve_endpoint(ep_s, pad_nets, all_nets)
        if kind != "PAD":
            results.append(AssertionResultItem("must_be_open", "FAIL", ep_s, "must_be_open 必须使用 REF.PIN（或 pad:REF.PIN）格式"))
            continue
        if err:
            unresolved_refs += 1
            results.append(AssertionResultItem("must_be_open", "FAIL", ep_s, err))
        elif nets:
            results.append(
                AssertionResultItem(
                    "must_be_open",
                    "FAIL",
                    ep_s,
                    f"预期悬空 (NC)，实际连入网络：{sorted(nets)}",
                    {"nets": sorted(nets)},
                )
            )
        else:
            results.append(AssertionResultItem("must_be_open", "PASS", ep_s, "确认悬空 (NC)"))

    for ep, expected_net in pad_net_equals.items():
        if not isinstance(ep, str) or not ep.strip() or not isinstance(expected_net, str) or not expected_net.strip():
            results.append(
                AssertionResultItem("pad_net_equals", "FAIL", str(ep), "pad_net_equals 键与期望网络名均必须为非空字符串")
            )
            unresolved_refs += 1
            continue
        ep_s = ep.strip()
        exp_s = expected_net.strip()
        kind, nets, raw_set, _, err = _resolve_endpoint(ep_s, pad_nets, all_nets)
        if kind != "PAD":
            results.append(AssertionResultItem("pad_net_equals", "FAIL", ep_s, "pad_net_equals 键必须为 REF.PIN（或 pad:REF.PIN）格式"))
            continue
        if err:
            unresolved_refs += 1
            results.append(AssertionResultItem("pad_net_equals", "FAIL", ep_s, err))
        elif raw_set == {exp_s}:
            results.append(AssertionResultItem("pad_net_equals", "PASS", ep_s, f"全部物理焊盘严格匹配 {exp_s}"))
        else:
            results.append(
                AssertionResultItem(
                    "pad_net_equals",
                    "FAIL",
                    ep_s,
                    f"预期全部物理焊盘严格匹配 {exp_s}，实际集合为 {sorted(n or '<NC>' for n in raw_set)}",
                    {"expected": exp_s, "actual": sorted(n or "<NC>" for n in raw_set)},
                )
            )

    reconcile = reconcile_sch_pcb(snap)
    if reconcile.only_in_sch:
        results.append(
            AssertionResultItem(
                "sch_pcb_reconcile",
                "FAIL",
                ",".join(reconcile.only_in_sch),
                f"以下原理图器件未同步落盘至 PCB：{reconcile.only_in_sch}",
                {"only_in_sch": reconcile.only_in_sch},
            )
        )
    if reconcile.only_in_pcb:
        warnings.append(f"以下位号仅存在于 PCB 而未在原理图出现：{reconcile.only_in_pcb}")
    if reconcile.attribute_mismatches:
        warnings.append(
            f"SCH/PCB 器件属性存在 {len(reconcile.attribute_mismatches)} 处不一致（请以原理图为唯一选型真值同步）"
        )

    passed = sum(1 for r in results if r.status == "PASS")
    failed = sum(1 for r in results if r.status == "FAIL")

    if failed > 0:
        verdict = "BLOCK"
    elif warnings:
        verdict = "CONDITIONAL_PASS"
    else:
        verdict = "PASS"

    return NetlistAssertReport(
        project_name=snap.project_name,
        project_tree_sha256=snap.project_tree_sha256,
        assertions_path=ap.resolve().as_posix(),
        verdict=verdict,
        total_assertions=len(results),
        passed_assertions=passed,
        failed_assertions=failed,
        negative_assertions=len(must_not_connect),
        unresolved_references=unresolved_refs,
        conflicting_pads=conflicting_pads,
        warnings=warnings,
        results=results,
        sch_pcb_reconcile=reconcile,
    )
