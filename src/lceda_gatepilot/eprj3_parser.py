"""V3 .eprj3 / .esch2 / .epcb2 eventual-consistency parser and PCB 2D transformer."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from .models import (
    ComponentInfo,
    HoleInfo,
    LayerInfo,
    PadInfo,
    PourInfo,
    ProjectSnapshot,
    RegionInfo,
    SchematicComponentSummary,
    SilkItem,
    TrackInfo,
    V3DocScope,
    V3Record,
    ViaInfo,
)

MIL_TO_MM = 0.0254
SCH_UNIT_TO_MM = 0.254  # 10 mil

# 已知的 V3 记录类型白名单，其余记录计入 unknown_record_counts 以供门禁评估覆盖度
KNOWN_V3_TYPES = {
    "DOCHEAD",
    "DELETE_DOC",
    "META",
    "CANVAS",
    "PRIMITIVE",
    "LAYER",
    "LAYER_PHYS",
    "ACTIVE_LAYER",
    "RULE_TEMPLATE",
    "RULE",
    "RULE_SELECTOR",
    "SILK_OPTS",
    "D3_ATTRIBUTE",
    "PREFERENCE",
    "PANELIZE",
    "NET",
    "PAD_NET",
    "FOOTPRINT_NET",
    "COMPONENT",
    "ATTR",
    "POLY",
    "PAD",
    "REGION",
    "VIA",
    "LINE",
    "ARC",
    "POUR",
    "POURED",
    "STRING",
    "FILL",
    "RECT",
    "CIRCLE",
    "ELLIPSE",
    "PIN",
    "PART",
    "WIRE",
    "ELE_PLACEHOLDER",
    "IMAGE",
    "DIMENSION",
}

BOTTOM_MIRROR_LAYER_MAP: dict[int, int] = {
    1: 2,
    2: 1,
    3: 4,
    4: 3,
    5: 6,
    6: 5,
    7: 8,
    8: 7,
    9: 10,
    10: 9,
    58: 59,
    59: 58,
}


def canonical_id(raw_id: Any) -> str:
    if isinstance(raw_id, str):
        return raw_id
    return json.dumps(raw_id, ensure_ascii=False, separators=(",", ":"))


def mirror_layer_for_bottom(layer_id: int) -> int:
    return BOTTOM_MIRROR_LAYER_MAP.get(layer_id, layer_id)


def transform_pcb_point(
    lx_mil: float,
    ly_mil: float,
    cx_mil: float,
    cy_mil: float,
    angle_deg: float,
    is_bottom: bool,
) -> tuple[float, float]:
    """
    依据 lceda-pro v4.1.126 实测契约将封装局部坐标 (mil) 变换为 PCB 板级坐标 (mm)：
    - Top (layerId=1):  p_board = t + R(+angle) * (lx,  ly)
    - Bot (layerId=2):  p_board = t + R(+angle) * (lx, -ly)
    """
    mx = lx_mil
    my = -ly_mil if is_bottom else ly_mil
    rad = math.radians(angle_deg)
    ca = math.cos(rad)
    sa = math.sin(rad)
    bx_mil = cx_mil + (mx * ca - my * sa)
    by_mil = cy_mil + (mx * sa + my * ca)
    return bx_mil * MIL_TO_MM, by_mil * MIL_TO_MM


def decode_v3_path(path_tokens: Any, scale_to_mm: float) -> list[list[tuple[float, float]]]:
    """
    解码嘉立创 V3 path 语法为封闭多边形列表 (单位 mm)。
    支持：
    - [["R", x, y, w, h, rx, ry]] (带可选倒角矩形，V3 path 中 y 为上/下基点，w, -h 或 +h 按数值范围处理)
    - [["CIRCLE", cx, cy, r]]
    - [x0, y0, "L", x1, y1, ..., "ARC", sweep_deg, ex, ey, ...]
    """
    if not isinstance(path_tokens, list) or not path_tokens:
        return []

    polygons: list[list[tuple[float, float]]] = []
    # 检查嵌套列表写法 ([["R", ...]] 或 [["CIRCLE", ...]] 或 [[x0, y0, "L", ...]])
    if isinstance(path_tokens[0], list):
        for sub in path_tokens:
            polygons.extend(decode_v3_path(sub, scale_to_mm))
        return polygons

    first = path_tokens[0]
    if first == "R" and len(path_tokens) >= 5:
        x = float(path_tokens[1]) * scale_to_mm
        y = float(path_tokens[2]) * scale_to_mm
        w = float(path_tokens[3]) * scale_to_mm
        h = float(path_tokens[4]) * scale_to_mm
        # 注意 REGION PROHIBIT 示例: ["R", 0, 2952.75, 866.14, 0, 0] 或 ["R", x, y, w, h, ...]
        x1, x2 = sorted((x, x + w))
        # V3 矩形第 4 项若为高度，部分图元以 (y - h) 或 (y + h) 存：PROHIBIT 矩形 y=2952.75(75mm) h=944.88?
        # 实测检查：7e6fe4f2ffd20887 path=[["R", 0, 2952.7559, 944.8819, 866.1417, 0, 0]]
        # 这里 path[1]=0, path[2]=2952.7559(75mm顶边!), path[3]=944.8819(24mm宽!), path[4]=866.1417(22mm高向下)!
        # 因此 ["R", x_left, y_top, width, height, ...] 中若 y 处于正象限常见为 top-down (y 到 y - h)
        # 为严谨起见，同时检查是否 y - h >= 0；更精准地从图元解析规范确认：R 是 (x, y_top, width, height) 即 y_bottom = y - h
        y_top = y
        y_bot = y - h
        ya, yb = sorted((y_bot, y_top))
        return [[(x1, ya), (x2, ya), (x2, yb), (x1, yb)]]

    if first == "CIRCLE" and len(path_tokens) >= 4:
        cx = float(path_tokens[1]) * scale_to_mm
        cy = float(path_tokens[2]) * scale_to_mm
        r = abs(float(path_tokens[3])) * scale_to_mm
        pts = [
            (cx + r * math.cos(2.0 * math.pi * k / 24), cy + r * math.sin(2.0 * math.pi * k / 24))
            for k in range(24)
        ]
        return [pts]

    if isinstance(first, (int, float)) and len(path_tokens) >= 2:
        pts: list[tuple[float, float]] = [(float(path_tokens[0]) * scale_to_mm, float(path_tokens[1]) * scale_to_mm)]
        idx = 2
        mode = "L"
        while idx < len(path_tokens):
            tok = path_tokens[idx]
            if isinstance(tok, str):
                mode = tok
                idx += 1
                if mode == "ARC" and idx + 2 < len(path_tokens):
                    sweep_deg = float(path_tokens[idx])
                    ex = float(path_tokens[idx + 1]) * scale_to_mm
                    ey = float(path_tokens[idx + 2]) * scale_to_mm
                    sx, sy = pts[-1]
                    pts.extend(_sample_arc(sx, sy, ex, ey, sweep_deg, steps=12))
                    idx += 3
                continue
            if idx + 1 < len(path_tokens) and isinstance(path_tokens[idx + 1], (int, float)):
                pts.append((float(path_tokens[idx]) * scale_to_mm, float(path_tokens[idx + 1]) * scale_to_mm))
                idx += 2
            else:
                idx += 1
        if len(pts) >= 2:
            polygons.append(pts)
    return polygons


def _sample_arc(sx: float, sy: float, ex: float, ey: float, sweep_deg: float, steps: int = 12) -> list[tuple[float, float]]:
    if abs(sweep_deg) < 1e-3 or (abs(ex - sx) < 1e-9 and abs(ey - sy) < 1e-9):
        return [(ex, ey)]
    dx = ex - sx
    dy = ey - sy
    chord = math.hypot(dx, dy)
    half = math.radians(sweep_deg) / 2.0
    sin_half = math.sin(half)
    if abs(sin_half) < 1e-6:
        return [(ex, ey)]
    r = abs(chord / (2.0 * sin_half))
    # 弦中点到圆心垂直距离
    h = chord / (2.0 * math.tan(half))
    mx, my = (sx + ex) / 2.0, (sy + ey) / 2.0
    ux, uy = dx / chord, dy / chord
    # 左法向量 (-uy, ux)
    cx = mx - h * uy
    cy = my + h * ux
    start_a = math.atan2(sy - cy, sx - cx)
    out: list[tuple[float, float]] = []
    for s in range(1, steps + 1):
        a = start_a + math.radians(sweep_deg) * (s / steps)
        out.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return out


def parse_v3_file(path: Path) -> list[V3DocScope]:
    """
    严格按 DOCHEAD 分块隔离，执行 V3 最终一致性重放：
    - 胜出键: (ticket, header_client, line_no)
    - 检测同 ticket + 同 client 但载荷不一致的冲突并记录
    - 识别 ""、空载荷删除及 DELETE_DOC.isDelete 恢复
    """
    raw_bytes = path.read_bytes()
    text = raw_bytes.decode("utf-8-sig")
    lines = text.splitlines()
    scopes: list[V3DocScope] = []
    cur_scope: V3DocScope | None = None

    for line_no, raw_line in enumerate(lines, 1):
        stripped = raw_line.strip()
        if not stripped or "||" not in stripped:
            continue
        left, right = stripped.split("||", 1)
        if right.endswith("|"):
            right = right[:-1]
        meta = json.loads(left)
        rec_type = str(meta.get("type", ""))
        rec_id = canonical_id(meta.get("id", ""))
        ticket = int(meta.get("ticket", 0) or 0)

        deleted = False
        if right in ("", '""'):
            payload = None
            deleted = True
        else:
            payload = json.loads(right)

        if rec_type == "DOCHEAD":
            hdr = payload if isinstance(payload, dict) else {}
            cur_scope = V3DocScope(
                doc_index=len(scopes),
                doc_type=str(hdr.get("docType", "UNKNOWN")),
                uuid=str(hdr.get("uuid", "")),
                title="",
                client=str(hdr.get("client", "")),
                start_line=line_no,
                end_line=line_no,
                header_payload=hdr,
                max_ticket=ticket,
            )
            scopes.append(cur_scope)
            continue

        if cur_scope is None:
            continue

        cur_scope.end_line = line_no
        if ticket > cur_scope.max_ticket:
            cur_scope.max_ticket = ticket

        if rec_type not in KNOWN_V3_TYPES:
            cur_scope.unknown_types[rec_type] = cur_scope.unknown_types.get(rec_type, 0) + 1

        rec = V3Record(
            line_no=line_no,
            raw_line=raw_line,
            rec_type=rec_type,
            rec_id=rec_id,
            ticket=ticket,
            payload=payload,
            deleted=deleted,
            doc_index=cur_scope.doc_index,
        )
        cur_scope.records.append(rec)

        if rec_type == "DELETE_DOC":
            if isinstance(payload, dict):
                cur_scope.deleted_doc = bool(payload.get("isDelete", True))
            else:
                cur_scope.deleted_doc = True
            continue

        key = (rec_type, rec_id)
        prev = cur_scope.active_records.get(key)
        if prev is None:
            cur_scope.active_records[key] = rec
        else:
            if ticket > prev.ticket:
                cur_scope.active_records[key] = rec
            elif ticket == prev.ticket:
                cur_scope.warnings.append(
                    f"{path.name}:{line_no} 发现同票记录 {key} ticket={ticket} (prev@{prev.line_no})"
                )
                if prev.payload != rec.payload:
                    cur_scope.conflicts.append(
                        f"{path.name}:{line_no} 同票同client载荷冲突 {key} ticket={ticket}"
                    )
                cur_scope.active_records[key] = rec

    for scope in scopes:
        # 移除逻辑删除记录并提取标题
        cleaned: dict[tuple[str, str], V3Record] = {}
        for k, r in scope.active_records.items():
            if not r.deleted and r.payload is not None:
                cleaned[k] = r
                if k[0] == "META" and isinstance(r.payload, dict):
                    scope.title = str(r.payload.get("title", scope.title))
        scope.active_records = cleaned

    return scopes


def _hash_project_tree(project_dir: Path) -> str:
    h = hashlib.sha256()
    files = sorted(
        [
            p
            for p in project_dir.rglob("*")
            if p.is_file() and p.suffix.lower() in (".eprj3", ".esch2", ".epcb2", ".epan2", ".ecfg", ".evar")
        ],
        key=lambda x: x.relative_to(project_dir).as_posix(),
    )
    for fp in files:
        rel = fp.relative_to(project_dir).as_posix().encode("utf-8")
        h.update(rel)
        h.update(b"\0")
        h.update(fp.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def _parse_bool_attr(val: str | None) -> bool:
    if not val:
        return False
    return val.strip().lower() in ("1", "true", "yes", "y", "是", "dnp")


def _extract_attr_map(scope: V3DocScope) -> dict[str, dict[str, tuple[str, Any, V3Record]]]:
    """Return {parentId: {attrKey: (value_str, payload_dict, record)}}."""
    out: dict[str, dict[str, tuple[str, Any, V3Record]]] = {}
    for (rtype, _), rec in scope.active_records.items():
        if rtype != "ATTR" or not isinstance(rec.payload, dict):
            continue
        pid = rec.payload.get("parentId")
        key = rec.payload.get("key")
        if pid and key:
            val = rec.payload.get("value")
            val_str = "" if val is None else str(val)
            out.setdefault(str(pid), {})[str(key)] = (val_str, rec.payload, rec)
    return out


def _compute_pad_size_mm(pad_payload: dict[str, Any]) -> tuple[float, float, str]:
    dp = pad_payload.get("defaultPad") or {}
    w = float(dp.get("width", 0.0) or 0.0) * MIL_TO_MM
    h = float(dp.get("height", 0.0) or 0.0) * MIL_TO_MM
    pt = str(dp.get("padType", "RECT"))
    return w, h, pt


def parse_eprj3_project(project_dir: str | Path) -> ProjectSnapshot:
    """解析整个 .eprj3 文件夹工程为标准 ProjectSnapshot。"""
    root = Path(project_dir).resolve()
    eprj3_files = sorted(root.glob("*.eprj3"))
    if not eprj3_files:
        raise FileNotFoundError(f"在目录 {root} 下未找到 .eprj3 工程文件")
    eprj3_file = eprj3_files[0]
    eprj3_meta = json.loads(eprj3_file.read_text(encoding="utf-8-sig"))
    project_name = str(eprj3_meta.get("name") or root.name)

    pcb_files = sorted((root / "pcb").glob("*.epcb2")) if (root / "pcb").is_dir() else sorted(root.rglob("*.epcb2"))
    sch_files = sorted((root / "sch").rglob("*.esch2")) if (root / "sch").is_dir() else sorted(root.rglob("*.esch2"))

    snap = ProjectSnapshot(
        project_name=project_name,
        project_dir=root.as_posix(),
        eprj3_file=eprj3_file.as_posix(),
        pcb_file=pcb_files[0].as_posix() if pcb_files else None,
        sch_files=[f.as_posix() for f in sch_files],
        project_tree_sha256=_hash_project_tree(root),
    )

    # 1. 解析原理图文件（用于器件级 BOM 与属性交叉核对）
    for sf in sch_files:
        sch_scopes = parse_v3_file(sf)
        for sc in sch_scopes:
            if sc.deleted_doc:
                continue
            for uk, uc in sc.unknown_types.items():
                snap.unknown_record_counts[uk] = snap.unknown_record_counts.get(uk, 0) + uc
            snap.replay_warnings.extend(sc.warnings)
            snap.replay_conflicts.extend(sc.conflicts)
            if sc.doc_type != "SCH_PAGE":
                continue
            attr_map = _extract_attr_map(sc)
            for (rtype, comp_id), rec in sc.active_records.items():
                if rtype != "COMPONENT" or not isinstance(rec.payload, dict):
                    continue
                comp_attrs = attr_map.get(comp_id, {})
                raw_inline = rec.payload.get("attrs") or {}
                designator = comp_attrs.get("Designator", ("", None, None))[0]
                if not designator or designator.startswith(("GND", "VCC", "PWR", "#")):
                    # 原理图中电源/网标图元也是 COMPONENT，通常 Designator 为空或内部标号
                    continue
                if "Add into BOM" in raw_inline and str(raw_inline.get("Add into BOM")).lower() == "no":
                    continue
                dev_uuid = ""
                dev_name = ""
                if "DeviceName" in raw_inline:
                    try:
                        dn = json.loads(raw_inline["DeviceName"])
                        dev_uuid = str(dn.get("uuid", ""))
                        dev_name = str(dn.get("name", ""))
                    except Exception:
                        dev_name = str(raw_inline["DeviceName"])

                sup_part = comp_attrs.get("Supplier Part", ("", None, None))[0] or str(raw_inline.get("Supplier Part", "") or "")
                mfg_part = comp_attrs.get("Manufacturer Part", ("", None, None))[0] or str(raw_inline.get("Manufacturer Part", "") or "")
                val = comp_attrs.get("Value", ("", None, None))[0] or comp_attrs.get("Name", ("", None, None))[0] or str(raw_inline.get("Value", "") or "")
                dnp = _parse_bool_attr(comp_attrs.get("DNP", ("", None, None))[0]) or _parse_bool_attr(str(raw_inline.get("DNP", "")))
                ex_bom = _parse_bool_attr(comp_attrs.get("Exclude from BOM", ("", None, None))[0]) or (
                    comp_attrs.get("Add into BOM", ("", None, None))[0].strip().lower() == "no"
                )
                attr_ids = {k: v[2].rec_id for k, v in comp_attrs.items() if v[2] is not None}
                snap.sch_components.append(
                    SchematicComponentSummary(
                        comp_id=comp_id,
                        designator=designator,
                        device_uuid=dev_uuid,
                        device_name=dev_name,
                        supplier_part=sup_part,
                        manufacturer_part=mfg_part,
                        value=val,
                        dnp=dnp,
                        exclude_from_bom=ex_bom,
                        source_file=sf.as_posix(),
                        attr_ids=attr_ids,
                    )
                )

    if not pcb_files:
        return snap

    # 2. 解析主 PCB 文件
    pcb_path = pcb_files[0]
    pcb_scopes = parse_v3_file(pcb_path)
    fp_by_uuid: dict[str, V3DocScope] = {}
    pcb_scope: V3DocScope | None = None

    for sc in pcb_scopes:
        if sc.deleted_doc:
            continue
        if sc.max_ticket > snap.max_ticket_pcb:
            snap.max_ticket_pcb = sc.max_ticket
        for uk, uc in sc.unknown_types.items():
            snap.unknown_record_counts[uk] = snap.unknown_record_counts.get(uk, 0) + uc
        snap.replay_warnings.extend(sc.warnings)
        snap.replay_conflicts.extend(sc.conflicts)
        if sc.doc_type == "FOOTPRINT" and sc.uuid:
            fp_by_uuid[sc.uuid] = sc
        elif sc.doc_type == "PCB" and pcb_scope is None:
            pcb_scope = sc

    if pcb_scope is None:
        return snap

    snap.format_version = str(pcb_scope.header_payload.get("editVersion", ""))

    # 2.1 解析图层
    for (rtype, rid), rec in pcb_scope.active_records.items():
        if rtype == "LAYER" and isinstance(rec.payload, dict):
            try:
                lid = int(json.loads(rid)[1]) if rid.startswith("[") else int(rec.payload.get("layerId", 0))
            except Exception:
                continue
            ltype = str(rec.payload.get("layerType", ""))
            snap.layers[lid] = LayerInfo(
                layer_id=lid,
                layer_type=ltype,
                layer_name=str(rec.payload.get("layerName", "")),
                use=bool(rec.payload.get("use", True)),
                is_plane=(ltype == "PLANE"),
            )

    # 2.2 解析 PAD_NET 四元组与 ATTR
    pad_nets: dict[tuple[str, str], str] = {}  # (compId, padNum) -> net
    pad_nets_by_fp_pad: dict[tuple[str, str, str], str] = {}  # (compId, padNum, fpPadId) -> net
    for (rtype, rid), rec in pcb_scope.active_records.items():
        if rtype == "PAD_NET" and isinstance(rec.payload, dict) and rid.startswith("["):
            try:
                arr = json.loads(rid)
                if len(arr) >= 4:
                    _, cid, pnum, fpid = arr[0], str(arr[1]), str(arr[2]), str(arr[3])
                    net = str(rec.payload.get("padNet") or "")
                    pad_nets[(cid, pnum)] = net
                    pad_nets_by_fp_pad[(cid, pnum, fpid)] = net
            except Exception:
                continue

    pcb_attrs = _extract_attr_map(pcb_scope)

    # 2.3 解析板框 (OUTLINE layerId=11)
    outline_pts: list[tuple[float, float]] = []
    for (rtype, _), rec in pcb_scope.active_records.items():
        if not isinstance(rec.payload, dict):
            continue
        if rtype == "POLY" and rec.payload.get("layerId") == 11:
            polys = decode_v3_path(rec.payload.get("path"), MIL_TO_MM)
            if polys:
                outline_pts = polys[0]
                break
    snap.board_outline_mm = outline_pts
    if outline_pts:
        xs = [p[0] for p in outline_pts]
        ys = [p[1] for p in outline_pts]
        snap.board_bbox_mm = (min(xs), min(ys), max(xs), max(ys))

    # 2.4 解析 COMPONENT 及嵌入式 FOOTPRINT 变换
    for (rtype, comp_id), rec in pcb_scope.active_records.items():
        if rtype != "COMPONENT" or not isinstance(rec.payload, dict):
            continue
        d = rec.payload
        comp_attr = pcb_attrs.get(comp_id, {})
        inline = d.get("attrs") or {}
        designator = comp_attr.get("Designator", ("", None, None))[0] or str(inline.get("Designator", ""))
        fp_uuid = comp_attr.get("Footprint", ("", None, None))[0] or str(inline.get("Footprint", ""))
        cx_mil = float(d.get("x", 0.0) or 0.0)
        cy_mil = float(d.get("y", 0.0) or 0.0)
        angle_deg = float(d.get("angle", 0.0) or 0.0)
        layer_id = int(d.get("layerId", 1) or 1)
        is_bottom = layer_id == 2
        side = "BOTTOM" if is_bottom else "TOP"

        dev_uuid = comp_attr.get("Device", ("", None, None))[0]
        dev_name = ""
        if "DeviceName" in inline:
            try:
                dn = json.loads(inline["DeviceName"])
                dev_name = str(dn.get("name", ""))
                if not dev_uuid:
                    dev_uuid = str(dn.get("uuid", ""))
            except Exception:
                dev_name = str(inline["DeviceName"])

        sup_part = comp_attr.get("Supplier Part", ("", None, None))[0] or str(inline.get("Supplier Part", "") or "")
        mfg_part = comp_attr.get("Manufacturer Part", ("", None, None))[0] or str(inline.get("Manufacturer Part", "") or "")
        sup_name = comp_attr.get("Supplier", ("", None, None))[0] or str(inline.get("Supplier", "") or "")
        val = comp_attr.get("Value", ("", None, None))[0] or str(inline.get("Value", "") or "")
        dnp = _parse_bool_attr(comp_attr.get("DNP", ("", None, None))[0]) or _parse_bool_attr(str(inline.get("DNP", "")))
        ex_bom = _parse_bool_attr(comp_attr.get("Exclude from BOM", ("", None, None))[0])

        des_rec = comp_attr.get("Designator")
        des_attr_id = des_rec[2].rec_id if des_rec and des_rec[2] else ""

        fp_name = ""
        pads: list[PadInfo] = []
        if fp_uuid and fp_uuid in fp_by_uuid:
            fp_sc = fp_by_uuid[fp_uuid]
            fp_name = fp_sc.title
            for (frtype, fid), frec in fp_sc.active_records.items():
                if not isinstance(frec.payload, dict):
                    continue
                fd = frec.payload
                if frtype == "PAD":
                    lx = float(fd.get("centerX", 0.0) or 0.0)
                    ly = float(fd.get("centerY", 0.0) or 0.0)
                    bx, by = transform_pcb_point(lx, ly, cx_mil, cy_mil, angle_deg, is_bottom)
                    pw, ph, ptype = _compute_pad_size_mm(fd)
                    plid = int(fd.get("layerId", 1) or 1)
                    eff_layer = mirror_layer_for_bottom(plid) if (is_bottom and plid != 12) else plid
                    pnum = str(fd.get("num", ""))
                    pad_angle = (float(fd.get("padAngle", 0.0) or 0.0) + angle_deg) % 360.0
                    net = pad_nets_by_fp_pad.get((comp_id, pnum, fid)) or pad_nets.get((comp_id, pnum), "")

                    hole_obj = fd.get("hole")
                    plated = bool(fd.get("plated", True))
                    hw_mm = float(hole_obj.get("width", 0.0) or 0.0) * MIL_TO_MM if isinstance(hole_obj, dict) else None
                    hh_mm = float(hole_obj.get("height", 0.0) or 0.0) * MIL_TO_MM if isinstance(hole_obj, dict) else None
                    htype = str(hole_obj.get("holeType", "ROUND")) if isinstance(hole_obj, dict) else None

                    top_exp = fd.get("topSolderExpansion")
                    bot_exp = fd.get("bottomSolderExpansion")
                    top_exp_mm = float(top_exp) * MIL_TO_MM if top_exp is not None else None
                    bot_exp_mm = float(bot_exp) * MIL_TO_MM if bot_exp is not None else None
                    if is_bottom:
                        top_exp_mm, bot_exp_mm = bot_exp_mm, top_exp_mm

                    pad_obj = PadInfo(
                        pad_id=fid,
                        num=pnum,
                        comp_id=comp_id,
                        designator=designator,
                        layer_id=eff_layer,
                        x_mm=bx,
                        y_mm=by,
                        width_mm=pw,
                        height_mm=ph,
                        angle_deg=pad_angle,
                        pad_type=ptype,
                        net=net,
                        plated=plated,
                        hole_width_mm=hw_mm,
                        hole_height_mm=hh_mm,
                        hole_type=htype,
                        top_solder_exp_mm=top_exp_mm,
                        bottom_solder_exp_mm=bot_exp_mm,
                        source_file=pcb_path.as_posix(),
                        source_doc_uuid=fp_uuid,
                        source_ticket=frec.ticket,
                    )
                    pads.append(pad_obj)
                    if net:
                        snap.nets.setdefault(net, []).append(f"{designator}.{pnum}")
                    if hole_obj and not plated:
                        snap.holes.append(
                            HoleInfo(
                                hole_id=f"{comp_id}:{fid}",
                                kind="NPTH_SLOT" if htype == "SLOT" else "NPTH_PAD",
                                x_mm=bx,
                                y_mm=by,
                                width_mm=hw_mm or 0.0,
                                height_mm=hh_mm or 0.0,
                                hole_type=htype or "ROUND",
                                angle_deg=pad_angle,
                                comp_id=comp_id,
                                designator=designator,
                                own_copper_d_mm=max(pw, ph),
                                source_file=pcb_path.as_posix(),
                                source_doc_uuid=fp_uuid,
                                source_ticket=frec.ticket,
                            )
                        )
                elif frtype in ("LINE", "POLY") and fd.get("layerId") in (3, 4):
                    flid = int(fd.get("layerId"))
                    eff_layer = mirror_layer_for_bottom(flid) if is_bottom else flid
                    if frtype == "LINE":
                        x1, y1 = transform_pcb_point(float(fd["startX"]), float(fd["startY"]), cx_mil, cy_mil, angle_deg, is_bottom)
                        x2, y2 = transform_pcb_point(float(fd["endX"]), float(fd["endY"]), cx_mil, cy_mil, angle_deg, is_bottom)
                        snap.silk_items.append(
                            SilkItem(
                                item_id=f"{comp_id}:{fid}",
                                origin="footprint_silk",
                                layer_id=eff_layer,
                                kind="segment",
                                x_mm=x1,
                                y_mm=y1,
                                x2_mm=x2,
                                y2_mm=y2,
                                width_mm=float(fd.get("width", 6.0) or 6.0) * MIL_TO_MM,
                                comp_id=comp_id,
                                designator=designator,
                                editable_board_level=False,
                                source_file=pcb_path.as_posix(),
                                source_doc_uuid=fp_uuid,
                                source_ticket=frec.ticket,
                            )
                        )
                    else:
                        local_polys = decode_v3_path(fd.get("path"), 1.0)  # 先保持 mil 以便变换
                        for lp in local_polys:
                            bpts = [transform_pcb_point(px, py, cx_mil, cy_mil, angle_deg, is_bottom) for px, py in lp]
                            snap.silk_items.append(
                                SilkItem(
                                    item_id=f"{comp_id}:{fid}",
                                    origin="footprint_silk",
                                    layer_id=eff_layer,
                                    kind="polyline",
                                    points_mm=bpts,
                                    width_mm=float(fd.get("width", 6.0) or 6.0) * MIL_TO_MM,
                                    comp_id=comp_id,
                                    designator=designator,
                                    editable_board_level=False,
                                    source_file=pcb_path.as_posix(),
                                    source_doc_uuid=fp_uuid,
                                    source_ticket=frec.ticket,
                                )
                            )
                elif frtype == "STRING" and fd.get("layerId") in (3, 4):
                    flid = int(fd.get("layerId"))
                    eff_layer = mirror_layer_for_bottom(flid) if is_bottom else flid
                    bx, by = transform_pcb_point(float(fd.get("x", 0.0)), float(fd.get("y", 0.0)), cx_mil, cy_mil, angle_deg, is_bottom)
                    snap.silk_items.append(
                        SilkItem(
                            item_id=f"{comp_id}:{fid}",
                            origin="footprint_text",
                            layer_id=eff_layer,
                            kind="text_box",
                            text=str(fd.get("text", "")),
                            x_mm=bx,
                            y_mm=by,
                            height_mm=float(fd.get("fontSize", 40.0) or 40.0) * MIL_TO_MM,
                            width_mm=float(fd.get("strokeWidth", 6.0) or 6.0) * MIL_TO_MM,
                            angle_deg=(float(fd.get("angle", 0.0) or 0.0) + angle_deg) % 360.0,
                            comp_id=comp_id,
                            designator=designator,
                            editable_board_level=False,
                            source_file=pcb_path.as_posix(),
                            source_doc_uuid=fp_uuid,
                            source_ticket=frec.ticket,
                        )
                    )

        # 可见位号 ATTR (key == "Designator", valueVisible == true, layerId == 3/4)
        if des_rec and isinstance(des_rec[1], dict):
            ad = des_rec[1]
            arec = des_rec[2]
            alid = int(ad.get("layerId", 0) or 0)
            if bool(ad.get("valueVisible", False)) and alid in (3, 4) and ad.get("x") is not None and ad.get("y") is not None:
                snap.silk_items.append(
                    SilkItem(
                        item_id=arec.rec_id,
                        origin="board_attr_designator",
                        layer_id=alid,
                        kind="text_box",
                        text=designator,
                        x_mm=float(ad["x"]) * MIL_TO_MM,
                        y_mm=float(ad["y"]) * MIL_TO_MM,
                        height_mm=float(ad.get("fontSize", 45.0) or 45.0) * MIL_TO_MM,
                        width_mm=float(ad.get("strokeWidth", 6.0) or 6.0) * MIL_TO_MM,
                        angle_deg=float(ad.get("angle", 0.0) or 0.0),
                        comp_id=comp_id,
                        designator=designator,
                        editable_board_level=True,
                        attr_key="Designator",
                        source_file=pcb_path.as_posix(),
                        source_doc_uuid=pcb_scope.uuid,
                        source_ticket=arec.ticket,
                    )
                )

        raw_attrs_str = {k: v[0] for k, v in comp_attr.items()}
        snap.components.append(
            ComponentInfo(
                comp_id=comp_id,
                designator=designator,
                layer_id=layer_id,
                side=side,
                x_mm=cx_mil * MIL_TO_MM,
                y_mm=cy_mil * MIL_TO_MM,
                angle_deg=angle_deg,
                footprint_uuid=fp_uuid,
                footprint_name=fp_name,
                device_uuid=dev_uuid,
                device_name=dev_name,
                supplier_part=sup_part,
                manufacturer_part=mfg_part,
                supplier=sup_name,
                value=val,
                dnp=dnp,
                exclude_from_bom=ex_bom,
                pads=pads,
                raw_attrs=raw_attrs_str,
                designator_attr_id=des_attr_id,
                source_file=pcb_path.as_posix(),
                source_doc_uuid=pcb_scope.uuid,
                source_ticket=rec.ticket,
            )
        )

    # 2.5 解析板级孤立 PAD / VIA / LINE / REGION / POUR+POURED / STRING
    pours_map: dict[str, tuple[V3Record, dict[str, Any]]] = {}
    poured_map: dict[str, tuple[V3Record, dict[str, Any]]] = {}

    for (rtype, rid), rec in pcb_scope.active_records.items():
        if not isinstance(rec.payload, dict):
            continue
        d = rec.payload
        if rtype == "PAD":
            hole_obj = d.get("hole")
            plated = bool(d.get("plated", True))
            pw, ph, _ = _compute_pad_size_mm(d)
            bx = float(d.get("centerX", 0.0) or 0.0) * MIL_TO_MM
            by = float(d.get("centerY", 0.0) or 0.0) * MIL_TO_MM
            if hole_obj and not plated:
                hw = float(hole_obj.get("width", 0.0) or 0.0) * MIL_TO_MM
                hh = float(hole_obj.get("height", 0.0) or 0.0) * MIL_TO_MM
                ht = str(hole_obj.get("holeType", "ROUND"))
                snap.holes.append(
                    HoleInfo(
                        hole_id=rid,
                        kind="NPTH_SLOT" if ht == "SLOT" else "NPTH_PAD",
                        x_mm=bx,
                        y_mm=by,
                        width_mm=hw,
                        height_mm=hh,
                        hole_type=ht,
                        angle_deg=float(d.get("padAngle", 0.0) or 0.0),
                        own_copper_d_mm=max(pw, ph) if max(pw, ph) > 0.05 else 0.0,
                        source_file=pcb_path.as_posix(),
                        source_doc_uuid=pcb_scope.uuid,
                        source_ticket=rec.ticket,
                    )
                )
        elif rtype == "VIA":
            top_exp = d.get("topSolderExpansion")
            bot_exp = d.get("bottomSolderExpansion")
            top_exp_mm = float(top_exp) * MIL_TO_MM if top_exp is not None else None
            bot_exp_mm = float(bot_exp) * MIL_TO_MM if bot_exp is not None else None
            hole_mm = float(d.get("holeDiameter", 0.0) or 0.0) * MIL_TO_MM
            diam_mm = float(d.get("viaDiameter", 0.0) or 0.0) * MIL_TO_MM
            # 若明确为 null 则保守视为跟随规则开窗/盖油待规则判断，若设为小负值且覆盖孔径则判盖油
            tented_top = top_exp_mm is None or (top_exp_mm <= -hole_mm / 2.0)
            tented_bot = bot_exp_mm is None or (bot_exp_mm <= -hole_mm / 2.0)
            snap.vias.append(
                ViaInfo(
                    via_id=rid,
                    x_mm=float(d.get("centerX", 0.0) or 0.0) * MIL_TO_MM,
                    y_mm=float(d.get("centerY", 0.0) or 0.0) * MIL_TO_MM,
                    hole_mm=hole_mm,
                    diameter_mm=diam_mm,
                    net=str(d.get("netName") or ""),
                    via_type=str(d.get("viaType", "NORMAL")),
                    top_solder_exp_mm=top_exp_mm,
                    bottom_solder_exp_mm=bot_exp_mm,
                    tented_top=tented_top,
                    tented_bottom=tented_bot,
                    rule_name=str(d.get("ruleName") or ""),
                    source_file=pcb_path.as_posix(),
                    source_doc_uuid=pcb_scope.uuid,
                    source_ticket=rec.ticket,
                )
            )
        elif rtype == "LINE":
            lid = int(d.get("layerId", 1) or 1)
            linfo = snap.layers.get(lid)
            if linfo and linfo.layer_type in ("TOP", "BOTTOM", "SIGNAL", "PLANE"):
                snap.tracks.append(
                    TrackInfo(
                        track_id=rid,
                        layer_id=lid,
                        x1_mm=float(d.get("startX", 0.0) or 0.0) * MIL_TO_MM,
                        y1_mm=float(d.get("startY", 0.0) or 0.0) * MIL_TO_MM,
                        x2_mm=float(d.get("endX", 0.0) or 0.0) * MIL_TO_MM,
                        y2_mm=float(d.get("endY", 0.0) or 0.0) * MIL_TO_MM,
                        width_mm=float(d.get("width", 6.0) or 6.0) * MIL_TO_MM,
                        net=str(d.get("netName") or ""),
                        source_file=pcb_path.as_posix(),
                        source_doc_uuid=pcb_scope.uuid,
                        source_ticket=rec.ticket,
                    )
                )
            elif lid in (3, 4):
                snap.silk_items.append(
                    SilkItem(
                        item_id=rid,
                        origin="board_line",
                        layer_id=lid,
                        kind="segment",
                        x_mm=float(d.get("startX", 0.0) or 0.0) * MIL_TO_MM,
                        y_mm=float(d.get("startY", 0.0) or 0.0) * MIL_TO_MM,
                        x2_mm=float(d.get("endX", 0.0) or 0.0) * MIL_TO_MM,
                        y2_mm=float(d.get("endY", 0.0) or 0.0) * MIL_TO_MM,
                        width_mm=float(d.get("width", 6.0) or 6.0) * MIL_TO_MM,
                        editable_board_level=True,
                        source_file=pcb_path.as_posix(),
                        source_doc_uuid=pcb_scope.uuid,
                        source_ticket=rec.ticket,
                    )
                )
        elif rtype == "STRING" and int(d.get("layerId", 0) or 0) in (3, 4):
            snap.silk_items.append(
                SilkItem(
                    item_id=rid,
                    origin="board_string",
                    layer_id=int(d["layerId"]),
                    kind="text_box",
                    text=str(d.get("text", "")),
                    x_mm=float(d.get("x", 0.0) or 0.0) * MIL_TO_MM,
                    y_mm=float(d.get("y", 0.0) or 0.0) * MIL_TO_MM,
                    height_mm=float(d.get("fontSize", 40.0) or 40.0) * MIL_TO_MM,
                    width_mm=float(d.get("strokeWidth", 6.0) or 6.0) * MIL_TO_MM,
                    angle_deg=float(d.get("angle", 0.0) or 0.0),
                    editable_board_level=True,
                    source_file=pcb_path.as_posix(),
                    source_doc_uuid=pcb_scope.uuid,
                    source_ticket=rec.ticket,
                )
            )
        elif rtype == "REGION":
            reg_type = str(d.get("regionType", ""))
            prohibit = [str(p) for p in (d.get("prohibitType") or [])]
            polys = decode_v3_path(d.get("path"), MIL_TO_MM)
            is_rf = reg_type == "PROHIBIT" and any(pt in prohibit for pt in ("COPPER", "TRACK", "PLANE", "FILL"))
            snap.regions.append(
                RegionInfo(
                    region_id=rid,
                    layer_id=int(d.get("layerId", 12) or 12),
                    region_type=reg_type,
                    name=str(d.get("name", "")),
                    prohibit_types=prohibit,
                    polygon_mm=polys[0] if polys else [],
                    is_rf_keepout=is_rf,
                    source_file=pcb_path.as_posix(),
                    source_doc_uuid=pcb_scope.uuid,
                    source_ticket=rec.ticket,
                )
            )
        elif rtype == "POUR":
            pours_map[rid] = (rec, d)
        elif rtype == "POURED" and rid.startswith("["):
            try:
                arr = json.loads(rid)
                if len(arr) >= 2:
                    pours_pid = str(arr[1])
                    poured_map[pours_pid] = (rec, d)
            except Exception:
                continue

    for pid, (prec, pd) in pours_map.items():
        outline_polys = decode_v3_path(pd.get("path"), MIL_TO_MM)
        poured_entry = poured_map.get(pid)
        fills: list[list[tuple[float, float]]] = []
        poured_ticket: int | None = None
        stale = False
        if poured_entry is not None:
            pr, pd_filled = poured_entry
            poured_ticket = pr.ticket
            stale = poured_ticket < prec.ticket
            for pf in pd_filled.get("pourFill") or []:
                if not isinstance(pf, dict):
                    continue
                # 实测 POURED.pourFill[].path 单位直接为 mm
                fills.extend(decode_v3_path(pf.get("path"), 1.0))
        else:
            stale = True

        snap.pours.append(
            PourInfo(
                pour_id=pid,
                layer_id=int(pd.get("layerId", 1) or 1),
                name=str(pd.get("name", "")),
                net=str(pd.get("netName", "")),
                pour_ticket=prec.ticket,
                poured_ticket=poured_ticket,
                stale_poured=stale,
                outline_pts_mm=outline_polys[0] if outline_polys else [],
                fill_polygons_mm=fills,
                source_file=pcb_path.as_posix(),
                source_doc_uuid=pcb_scope.uuid,
            )
        )

    return snap
