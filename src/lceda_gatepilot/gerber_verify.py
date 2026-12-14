"""Independent Gerber, Excellon drill, outline, and BOM/CPL verification engine."""

from __future__ import annotations

import csv
import hashlib
import io
import math
import re
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .eprj3_parser import parse_eprj3_project
from .jlc_rules import evaluate_jlc_free_envelope
from .models import ProjectSnapshot

MAX_ZIP_FILES = 200
MAX_ZIP_TOTAL_BYTES = 64 * 1024 * 1024

NON_MFG_EXTENSIONS = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".svg", ".pdf", ".md", ".csv", ".tsv", ".bak", ".zip", ".html", ".log"}
)

DEFAULT_BLIND_SPOTS: tuple[str, ...] = (
    "未对 RS-274X 执行全像素光栅化与亚像素铜皮净距扫描（%LPC/%SR 已在解析阶段触发 INCOMPLETE 阻断，其余图形仅做结构与命令级计数校验）。",
    "未对内层电源/地平面进行热焊盘花焊盘宽度与回流散热评估。",
    "未做三维结构干涉与高速差分阻抗仿真（90Ω USB / 天线净空近场仅以设计规则为准）。",
    "BOM/CPL 仅核对位号覆盖与编码完整性，不代表立创商城实时库存与最新报价（实时价格请标为 ESTIMATE 或网页实测）。",
)


@dataclass
class GerberFileSummary:
    filename: str
    role: str
    size_bytes: int
    format_spec: str | None = None
    unit: str | None = None
    flash_count: int = 0
    draw_count: int = 0
    move_count: int = 0
    region_count: int = 0
    aperture_count: int = 0
    has_eof_m02: bool = False
    warnings: list[str] = field(default_factory=list)


@dataclass
class DrillHit:
    x_mm: float
    y_mm: float
    diameter_mm: float
    is_slot: bool = False
    start_x_mm: float | None = None
    start_y_mm: float | None = None
    end_x_mm: float | None = None
    end_y_mm: float | None = None


@dataclass
class DrillFileReport:
    filename: str
    unit: str
    zero_mode: str
    plating_declared: str | None  # PLATED | NON_PLATED | None
    tools: dict[str, float]
    raw_hit_count: int
    slot_count: int
    min_diameter_mm: float | None
    max_diameter_mm: float | None
    hits: list[DrillHit] = field(default_factory=list)
    unsupported_constructs: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "unit": self.unit,
            "zero_mode": self.zero_mode,
            "plating_declared": self.plating_declared,
            "tools": self.tools,
            "raw_hit_count": self.raw_hit_count,
            "slot_count": self.slot_count,
            "min_diameter_mm": self.min_diameter_mm,
            "max_diameter_mm": self.max_diameter_mm,
            "unsupported_constructs": self.unsupported_constructs,
            "warnings": self.warnings,
        }


@dataclass
class DrillSubsetProof:
    subset_file: str
    superset_file: str
    subset_hits: int
    superset_hits: int
    tolerance_mm: float


@dataclass
class DrillCensusReport:
    files: list[DrillFileReport] = field(default_factory=list)
    subset_proofs: list[DrillSubsetProof] = field(default_factory=list)
    equal_file_pairs: list[dict[str, Any]] = field(default_factory=list)
    raw_sum_hits: int = 0
    unique_total_hits: int = 0
    unique_plated_hits: int = 0
    unique_non_plated_hits: int = 0
    unique_unknown_plating_hits: int = 0
    unique_slot_count: int = 0
    min_diameter_mm: float | None = None
    conflicts: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "files": [f.to_public_dict() for f in self.files],
            "subset_proofs": [asdict(s) for s in self.subset_proofs],
            "equal_file_pairs": self.equal_file_pairs,
            "raw_sum_hits": self.raw_sum_hits,
            "unique_total_hits": self.unique_total_hits,
            "unique_plated_hits": self.unique_plated_hits,
            "unique_non_plated_hits": self.unique_non_plated_hits,
            "unique_unknown_plating_hits": self.unique_unknown_plating_hits,
            "unique_slot_count": self.unique_slot_count,
            "min_diameter_mm": self.min_diameter_mm,
            "conflicts": self.conflicts,
            "warnings": self.warnings,
        }


@dataclass
class OutlineReport:
    filename: str
    unit: str
    pen_width_mm: float
    min_x_mm: float
    max_x_mm: float
    min_y_mm: float
    max_y_mm: float
    centerline_width_mm: float
    centerline_height_mm: float
    nominal_width_mm: float
    nominal_height_mm: float
    ink_outer_width_mm: float
    ink_outer_height_mm: float
    stroke_count: int
    subpath_count: int
    closed_loop: bool
    warnings: list[str] = field(default_factory=list)


@dataclass
class BomCplReconcileReport:
    kind: str  # BOM | CPL
    file_path: str
    encoding: str
    delimiter: str
    row_count: int
    designator_count: int
    duplicate_designators: list[str] = field(default_factory=list)
    missing_from_file: list[str] = field(default_factory=list)
    extra_in_file: list[str] = field(default_factory=list)
    extra_dnp_in_file: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class GerberVerifyFinding:
    rule_id: str
    severity: str  # BLOCK | CONDITIONAL_PASS | INFO | INCOMPLETE
    message: str
    target: str = "GERBER"
    measured: Any = None
    expected: Any = None


@dataclass
class GerberVerifyReport:
    source_path: str
    gerber_sha256: str
    verdict: str  # PASS | CONDITIONAL_PASS | BLOCK | INCOMPLETE
    copper_layers: int
    file_roles: dict[str, list[str]]
    files: list[GerberFileSummary]
    outline: OutlineReport | None
    drill_census: DrillCensusReport
    jlc_free_envelope: dict[str, Any]
    project_reconciliation: dict[str, Any] | None
    bom_reconcile: BomCplReconcileReport | None
    cpl_reconcile: BomCplReconcileReport | None
    unsupported_constructs: list[str]
    fact_grades: dict[str, str]
    findings: list[GerberVerifyFinding]
    blind_spots: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "gerber_sha256": self.gerber_sha256,
            "verdict": self.verdict,
            "copper_layers": self.copper_layers,
            "file_roles": self.file_roles,
            "files": [asdict(f) for f in self.files],
            "outline": asdict(self.outline) if self.outline else None,
            "drill_census": self.drill_census.to_dict(),
            "jlc_free_envelope": self.jlc_free_envelope,
            "project_reconciliation": self.project_reconciliation,
            "bom_reconcile": asdict(self.bom_reconcile) if self.bom_reconcile else None,
            "cpl_reconcile": asdict(self.cpl_reconcile) if self.cpl_reconcile else None,
            "unsupported_constructs": self.unsupported_constructs,
            "fact_grades": self.fact_grades,
            "findings": [asdict(f) for f in self.findings],
            "blind_spots": self.blind_spots,
        }


def _looks_like_excellon(text: str) -> bool:
    head = "\n".join(text.splitlines()[:50]).upper()
    return ("M48" in head or "METRIC" in head or "INCH" in head) and bool(
        re.search(r"(?m)^T\d+(?:[FS][\d.]+)*C[\d.]+", head)
    )


def classify_gerber_role(filename: str, text: str = "") -> str:
    """Classify a Gerber/Excellon/aux file into a normalized manufacturing role."""
    norm = filename.replace("\\", "/")
    parts = [p for p in norm.split("/") if p]
    if any(p == "__MACOSX" or p.startswith("._") for p in parts):
        return "AUX"
    name = Path(norm).name
    lower = name.lower()
    ext = Path(lower).suffix

    if ext in NON_MFG_EXTENSIONS:
        return "AUX"
    if ext in (".drl", ".xln"):
        return "DRILL"
    if ext == ".txt":
        return "DRILL" if _looks_like_excellon(text) else "AUX"
    if ext == ".gtl" or "toplayer" in lower or re.search(r"(?:^|[-_.])f[._]cu(?:\.|$)", lower):
        return "TOP_COPPER"
    if ext == ".gbl" or "bottomlayer" in lower or re.search(r"(?:^|[-_.])b[._]cu(?:\.|$)", lower):
        return "BOTTOM_COPPER"
    if re.match(r"^\.(?:g|gl|gp)\d+$", ext) or re.search(r"inner\d+|in\d+[._]cu", lower):
        return "INNER_COPPER"
    if ext == ".gts" or "topsoldermask" in lower or re.search(r"(?:^|[-_.])f[._]mask(?:\.|$)", lower):
        return "TOP_MASK"
    if ext == ".gbs" or "bottomsoldermask" in lower or re.search(r"(?:^|[-_.])b[._]mask(?:\.|$)", lower):
        return "BOTTOM_MASK"
    if ext == ".gto" or "topsilkscreen" in lower or re.search(r"(?:^|[-_.])f[._]silks", lower):
        return "TOP_SILK"
    if ext == ".gbo" or "bottomsilkscreen" in lower or re.search(r"(?:^|[-_.])b[._]silks", lower):
        return "BOTTOM_SILK"
    if ext == ".gtp" or "toppastemask" in lower or re.search(r"(?:^|[-_.])f[._]paste", lower):
        return "TOP_PASTE"
    if ext == ".gbp" or "bottompastemask" in lower or re.search(r"(?:^|[-_.])b[._]paste", lower):
        return "BOTTOM_PASTE"
    if ext in (".gko", ".gm1") or "boardoutline" in lower or "edge_cuts" in lower or "outline" in lower:
        return "OUTLINE"
    if ext in (".gdd", ".gdl") or lower.endswith(".json"):
        return "AUX"
    return "AUX"


def _load_gerber_inputs(gerber_path: Path) -> tuple[dict[str, bytes], str, str]:
    if not gerber_path.exists():
        raise FileNotFoundError(f"Gerber 路径不存在：{gerber_path}")
    files: dict[str, bytes] = {}
    seen_norm: set[str] = set()
    h = hashlib.sha256()

    if gerber_path.is_file():
        if gerber_path.suffix.lower() != ".zip":
            raise ValueError(f"仅支持 Gerber .zip 压缩包或文件夹，收到：{gerber_path}")
        raw_zip = gerber_path.read_bytes()
        h.update(raw_zip)
        with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            if len(infos) > MAX_ZIP_FILES:
                raise ValueError(f"Gerber 压缩包内文件数量 ({len(infos)}) 超过安全上限 {MAX_ZIP_FILES}")
            total_uncompressed = 0
            for info in infos:
                norm_name = info.filename.replace("\\", "/").lstrip("./")
                if any(p == "__MACOSX" or p.startswith("._") for p in norm_name.split("/")):
                    continue
                if ".." in Path(norm_name).parts:
                    raise ValueError(f"Gerber 压缩包包含不安全相对路径：{info.filename}")
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_ZIP_TOTAL_BYTES:
                    raise ValueError("Gerber 压缩包解压总字节数超过 64 MB 安全限制")
                key = norm_name.lower()
                if key in seen_norm:
                    raise ValueError(f"Gerber 压缩包存在重复规范化文件名：{norm_name}")
                seen_norm.add(key)
                data = zf.read(info.filename)
                if len(data) > MAX_ZIP_TOTAL_BYTES:
                    raise ValueError(f"Gerber 单文件过大：{norm_name}")
                files[norm_name] = data
    else:
        for p in sorted(gerber_path.rglob("*"), key=lambda x: x.as_posix()):
            if not p.is_file():
                continue
            rel = p.relative_to(gerber_path).as_posix()
            if any(part == "__MACOSX" or part.startswith("._") for part in rel.split("/")):
                continue
            data = p.read_bytes()
            files[rel] = data
            h.update(rel.encode("utf-8"))
            h.update(b"\0")
            h.update(data)

    if not files:
        raise ValueError(f"Gerber 输入为空：{gerber_path}")
    return files, gerber_path.resolve().as_posix(), h.hexdigest()


def _decode_excellon_coord(raw: str, int_digits: int, dec_digits: int, zero_mode: str, unit_scale_mm: float) -> float:
    """Decode Excellon coordinate following CNC-7 / KiCad convention:
    TZ (retain trailing zeros, omit leading zeros) -> rjust;
    LZ (retain leading zeros, omit trailing zeros) -> ljust.
    """
    if "." in raw:
        return float(raw) * unit_scale_mm
    sign = -1.0 if raw.startswith("-") else 1.0
    digits = raw.lstrip("+-")
    if not digits.isdigit():
        raise ValueError(f"非法 Excellon 坐标值：{raw}")
    total = int_digits + dec_digits
    if len(digits) > total:
        raise ValueError(f"Excellon 坐标位数 {len(digits)} 超出格式定义 {int_digits}.{dec_digits} ({raw})")
    if zero_mode == "LZ":
        padded = digits.ljust(total, "0")
    else:
        padded = digits.rjust(total, "0")
    val = int(padded) / (10 ** dec_digits)
    return sign * val * unit_scale_mm


def _norm_tool_name(raw_tool: str) -> str:
    m = re.match(r"^T0*(\d+)$", raw_tool.upper())
    if m:
        return f"T{int(m.group(1)):02d}"
    return raw_tool.upper()


def parse_excellon_text(filename: str, text: str) -> DrillFileReport:
    """Parse an Excellon drill file without trusting its filename for plating status."""
    unit = "METRIC"
    unit_scale_mm = 1.0
    zero_mode = "TZ"
    int_digits = 4
    dec_digits = 5
    plating_declared: str | None = None
    plating_set: set[str] = set()
    tools: dict[str, float] = {}
    hits: list[DrillHit] = []
    warnings: list[str] = []
    unsupported: list[str] = []

    in_header = False
    header_closed = False
    current_tool: str | None = None
    last_x: float | None = None
    last_y: float | None = None
    slot_count = 0

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(";"):
            upper = line.upper()
            if "TYPE=NON_PLATED" in upper or "TYPE=NPTH" in upper:
                plating_declared = "NON_PLATED"
                plating_set.add("NON_PLATED")
            elif "TYPE=PLATED" in upper or "TYPE=PTH" in upper:
                plating_declared = "PLATED"
                plating_set.add("PLATED")
            continue

        upper = line.upper()
        if upper == "M48":
            in_header = True
            continue
        if upper in ("%", "M95"):
            in_header = False
            header_closed = True
            continue
        if upper == "M30":
            break
        if upper == "G91":
            unsupported.append(f"{filename}: 包含增量坐标模式 G91")
            continue

        if upper.startswith("METRIC"):
            unit = "METRIC"
            unit_scale_mm = 1.0
            if "TZ" in upper:
                zero_mode = "TZ"
            elif "LZ" in upper:
                zero_mode = "LZ"
            m_fmt = re.search(r"(0+)\.(0+)", upper)
            if m_fmt:
                int_digits = len(m_fmt.group(1))
                dec_digits = len(m_fmt.group(2))
            continue
        if upper.startswith("INCH"):
            unit = "INCH"
            unit_scale_mm = 25.4
            int_digits, dec_digits = 2, 4
            if "TZ" in upper:
                zero_mode = "TZ"
            elif "LZ" in upper:
                zero_mode = "LZ"
            m_fmt = re.search(r"(0+)\.(0+)", upper)
            if m_fmt:
                int_digits = len(m_fmt.group(1))
                dec_digits = len(m_fmt.group(2))
            continue
        if upper.startswith("M71"):
            unit = "METRIC"
            unit_scale_mm = 1.0
            continue
        if upper.startswith("M72"):
            unit = "INCH"
            unit_scale_mm = 25.4
            continue

        m_tool_def = re.match(r"^(T\d+)(?:[FS][\d.]+)*C([\d.]+)$", upper)
        if m_tool_def:
            tname = _norm_tool_name(m_tool_def.group(1))
            dia_mm = float(m_tool_def.group(2)) * unit_scale_mm
            if dia_mm <= 0:
                unsupported.append(f"{filename}: 非法刀具直径 {tname}={dia_mm}")
            tools[tname] = round(dia_mm, 5)
            continue

        m_tool_sel = re.match(r"^(T\d+)$", upper)
        if m_tool_sel:
            if not header_closed and in_header:
                unsupported.append(f"{filename}: Header 内出现未带直径的刀具选择 {upper}")
                continue
            tname = _norm_tool_name(m_tool_sel.group(1))
            if tname == "T00":
                current_tool = None
            else:
                if tname not in tools:
                    unsupported.append(f"{filename}: 使用了未定义的刀具号 {tname}")
                current_tool = tname
            continue

        if upper in ("G71", "G72"):
            if upper == "G71":
                unit, unit_scale_mm = "METRIC", 1.0
            else:
                unit, unit_scale_mm, int_digits, dec_digits = "INCH", 25.4, 2, 4
            continue

        if upper in ("G90", "G05", "ICI,OFF") or upper.startswith(("FMAT,", "VER,")):
            if upper == "FMAT,1":
                unsupported.append(f"{filename}: 包含不支持的 Excellon FMAT,1 格式")
            continue

        if upper in ("ICI,ON", "G93", "M02") or upper.startswith(("R", "G93")):
            unsupported.append(f"{filename}: 包含未支持的 Excellon 指令 ({upper[:24]})")
            continue

        if upper.startswith(("G00", "G01", "G02", "G03")) and "G85" not in upper:
            unsupported.append(f"{filename}: 包含未完整建模的线性/圆弧铣槽路径 ({upper[:24]})")
            continue
        if upper in ("M15", "M16"):
            unsupported.append(f"{filename}: 包含铣削模式指令 {upper}")
            continue

        # G85 slot line: e.g. X1.0Y2.0G85X3.0Y2.0 (strict whitelist: no inline T/R prefixes)
        m_slot = re.match(
            r"^((?:X[+-]?[\d.]+)?(?:Y[+-]?[\d.]+)?)G85((?:X[+-]?[\d.]+)?(?:Y[+-]?[\d.]+)?)$",
            upper,
        )
        if "G85" in upper:
            if not m_slot or (not m_slot.group(1) and not m_slot.group(2)):
                unsupported.append(f"{filename}: G85 槽孔行包含未建模前/后缀或格式不支持 ({upper[:32]})")
                continue
            m1_x = re.search(r"X([+-]?[\d.]+)", m_slot.group(1))
            m1_y = re.search(r"Y([+-]?[\d.]+)", m_slot.group(1))
            m2_x = re.search(r"X([+-]?[\d.]+)", m_slot.group(2))
            m2_y = re.search(r"Y([+-]?[\d.]+)", m_slot.group(2))
            try:
                x1 = _decode_excellon_coord(m1_x.group(1), int_digits, dec_digits, zero_mode, unit_scale_mm) if m1_x else last_x
                y1 = _decode_excellon_coord(m1_y.group(1), int_digits, dec_digits, zero_mode, unit_scale_mm) if m1_y else last_y
                x2 = _decode_excellon_coord(m2_x.group(1), int_digits, dec_digits, zero_mode, unit_scale_mm) if m2_x else x1
                y2 = _decode_excellon_coord(m2_y.group(1), int_digits, dec_digits, zero_mode, unit_scale_mm) if m2_y else y1
            except ValueError as exc:
                unsupported.append(f"{filename}: {exc}")
                continue
            if x1 is None or y1 is None or x2 is None or y2 is None:
                unsupported.append(f"{filename}: G85 槽孔行出现缺失模态基准轴的单轴坐标 ({upper[:28]})")
                continue
            if current_tool is None or current_tool not in tools:
                unsupported.append(f"{filename}: 槽孔行缺少有效刀具选择")
            dia = tools.get(current_tool or "", 0.0)
            hits.append(
                DrillHit(
                    x_mm=(x1 + x2) / 2.0,
                    y_mm=(y1 + y2) / 2.0,
                    diameter_mm=dia,
                    is_slot=True,
                    start_x_mm=x1,
                    start_y_mm=y1,
                    end_x_mm=x2,
                    end_y_mm=y2,
                )
            )
            slot_count += 1
            last_x, last_y = x2, y2
            continue

        m_xy = re.match(r"^(?:X([+-]?[\d.]+))?(?:Y([+-]?[\d.]+))?$", upper)
        if m_xy and (m_xy.group(1) or m_xy.group(2)):
            if in_header and not header_closed:
                unsupported.append(f"{filename}: Header 未关闭即出现坐标记录 ({upper[:24]})")
                continue
            try:
                x = _decode_excellon_coord(m_xy.group(1), int_digits, dec_digits, zero_mode, unit_scale_mm) if m_xy.group(1) else last_x
                y = _decode_excellon_coord(m_xy.group(2), int_digits, dec_digits, zero_mode, unit_scale_mm) if m_xy.group(2) else last_y
            except ValueError as exc:
                unsupported.append(f"{filename}: {exc}")
                continue
            if x is None or y is None:
                unsupported.append(f"{filename}: 钻孔坐标行出现缺失模态基准轴的单轴坐标 ({upper[:24]})")
                continue
            if current_tool is None or current_tool not in tools:
                unsupported.append(f"{filename}: 钻孔坐标行缺少有效刀具选择")
            dia = tools.get(current_tool or "", 0.0)
            hits.append(DrillHit(x_mm=x, y_mm=y, diameter_mm=dia, is_slot=False))
            last_x, last_y = x, y
            continue

        # Any remaining unrecognized header/body command must be flagged rather than silently dropped
        unsupported.append(f"{filename}: 包含未识别的 Excellon 指令 ({upper[:28]})")

    if len(plating_set) > 1:
        unsupported.append(f"{filename}: 单份钻孔文件内存在冲突的 ;TYPE= 金属化声明 {sorted(plating_set)}")
        plating_declared = None
    elif plating_declared is None:
        warnings.append(f"{filename} 缺少 `;TYPE=PLATED` 或 `;TYPE=NON_PLATED` 注释声明，金属化属性未通过元数据证实。")

    if not hits and not unsupported:
        warnings.append(f"{filename} 未包含任何钻孔坐标记录（0 hits）。")

    dias = [h.diameter_mm for h in hits if h.diameter_mm > 0]
    return DrillFileReport(
        filename=filename,
        unit=unit,
        zero_mode=zero_mode,
        plating_declared=plating_declared,
        tools=tools,
        raw_hit_count=len(hits),
        slot_count=slot_count,
        min_diameter_mm=min(dias) if dias else None,
        max_diameter_mm=max(dias) if dias else None,
        hits=hits,
        unsupported_constructs=unsupported,
        warnings=warnings,
    )


def _hits_match(a: DrillHit, b: DrillHit, tol_mm: float = 0.02) -> bool:
    if a.is_slot != b.is_slot:
        return False
    if abs(a.diameter_mm - b.diameter_mm) > tol_mm:
        return False
    if a.is_slot:
        a_p1 = (a.start_x_mm if a.start_x_mm is not None else a.x_mm, a.start_y_mm if a.start_y_mm is not None else a.y_mm)
        a_p2 = (a.end_x_mm if a.end_x_mm is not None else a.x_mm, a.end_y_mm if a.end_y_mm is not None else a.y_mm)
        b_p1 = (b.start_x_mm if b.start_x_mm is not None else b.x_mm, b.start_y_mm if b.start_y_mm is not None else b.y_mm)
        b_p2 = (b.end_x_mm if b.end_x_mm is not None else b.x_mm, b.end_y_mm if b.end_y_mm is not None else b.y_mm)
        same_dir = math.hypot(a_p1[0] - b_p1[0], a_p1[1] - b_p1[1]) <= tol_mm and math.hypot(a_p2[0] - b_p2[0], a_p2[1] - b_p2[1]) <= tol_mm
        rev_dir = math.hypot(a_p1[0] - b_p2[0], a_p1[1] - b_p2[1]) <= tol_mm and math.hypot(a_p2[0] - b_p1[0], a_p2[1] - b_p1[1]) <= tol_mm
        return same_dir or rev_dir
    return math.hypot(a.x_mm - b.x_mm, a.y_mm - b.y_mm) <= tol_mm


def _build_spatial_index(hits: list[DrillHit], cell_mm: float) -> dict[tuple[int, int], list[int]]:
    grid: dict[tuple[int, int], list[int]] = {}
    for idx, h in enumerate(hits):
        key = (int(math.floor(h.x_mm / cell_mm)), int(math.floor(h.y_mm / cell_mm)))
        grid.setdefault(key, []).append(idx)
    return grid


def _is_subset_one_to_one(
    sub_hits: list[DrillHit],
    sup_hits: list[DrillHit],
    sup_grid: dict[tuple[int, int], list[int]],
    cell_mm: float,
    tol_mm: float,
) -> bool:
    """Prove 1-to-1 injective subset matching via Kuhn maximum-cardinality bipartite matching."""
    if not sub_hits:
        return True
    if len(sub_hits) > len(sup_hits):
        return False

    adj: list[list[int]] = []
    for ha in sub_hits:
        gx = int(math.floor(ha.x_mm / cell_mm))
        gy = int(math.floor(ha.y_mm / cell_mm))
        cands: list[tuple[float, int]] = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for idx in sup_grid.get((gx + dx, gy + dy), ()):
                    hb = sup_hits[idx]
                    if _hits_match(ha, hb, tol_mm=tol_mm):
                        cands.append((math.hypot(ha.x_mm - hb.x_mm, ha.y_mm - hb.y_mm), idx))
        if not cands:
            return False
        cands.sort()
        adj.append([idx for _, idx in cands])

    match_sup: list[int] = [-1] * len(sup_hits)

    def _dfs(u: int, visited: list[bool]) -> bool:
        for v in adj[u]:
            if visited[v]:
                continue
            visited[v] = True
            if match_sup[v] == -1 or _dfs(match_sup[v], visited):
                match_sup[v] = u
                return True
        return False

    for u in range(len(sub_hits)):
        if not _dfs(u, [False] * len(sup_hits)):
            return False
    return True


def build_drill_census(drill_files: list[DrillFileReport], tol_mm: float = 0.02) -> DrillCensusReport:
    """Prove strict subset/equal relationships between drill files and compute deduplicated union counts."""
    subset_proofs: list[DrillSubsetProof] = []
    equal_pairs: list[dict[str, Any]] = []
    conflicts: list[str] = []
    warnings: list[str] = []
    cell_mm = max(0.05, tol_mm * 2.0)

    for f in drill_files:
        warnings.extend(f.warnings)

    grids = [_build_spatial_index(f.hits, cell_mm) for f in drill_files]
    for i, fa in enumerate(drill_files):
        if not fa.hits:
            continue
        for j, fb in enumerate(drill_files):
            if i == j or len(fa.hits) > len(fb.hits):
                continue
            if _is_subset_one_to_one(fa.hits, fb.hits, grids[j], cell_mm, tol_mm):
                if len(fa.hits) < len(fb.hits):
                    subset_proofs.append(
                        DrillSubsetProof(
                            subset_file=fa.filename,
                            superset_file=fb.filename,
                            subset_hits=len(fa.hits),
                            superset_hits=len(fb.hits),
                            tolerance_mm=tol_mm,
                        )
                    )
                elif i < j:
                    equal_pairs.append(
                        {"file_a": fa.filename, "file_b": fb.filename, "hits": len(fa.hits)}
                    )

    unique_hits: list[tuple[DrillHit, str | None]] = []
    unique_grid: dict[tuple[int, int], list[int]] = {}
    for f in drill_files:
        for h in f.hits:
            gx = int(math.floor(h.x_mm / cell_mm))
            gy = int(math.floor(h.y_mm / cell_mm))
            matched_idx: int | None = None
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for idx in unique_grid.get((gx + dx, gy + dy), ()):
                        if _hits_match(h, unique_hits[idx][0], tol_mm=tol_mm):
                            matched_idx = idx
                            break
                    if matched_idx is not None:
                        break
                if matched_idx is not None:
                    break
            if matched_idx is None:
                new_idx = len(unique_hits)
                unique_hits.append((h, f.plating_declared))
                unique_grid.setdefault((gx, gy), []).append(new_idx)
            else:
                _, existing_plating = unique_hits[matched_idx]
                if existing_plating is None and f.plating_declared is not None:
                    unique_hits[matched_idx] = (unique_hits[matched_idx][0], f.plating_declared)
                elif (
                    existing_plating is not None
                    and f.plating_declared is not None
                    and existing_plating != f.plating_declared
                ):
                    conflicts.append(
                        f"同一孔位 ({h.x_mm:.3f}, {h.y_mm:.3f}) 在不同钻孔文件中声明了冲突电镀属性 ({existing_plating} vs {f.plating_declared})。"
                    )

    plated_cnt = sum(1 for _, p in unique_hits if p == "PLATED")
    non_plated_cnt = sum(1 for _, p in unique_hits if p == "NON_PLATED")
    unknown_cnt = sum(1 for _, p in unique_hits if p is None)
    slot_cnt = sum(1 for h, _ in unique_hits if h.is_slot)
    dias = [h.diameter_mm for h, _ in unique_hits if h.diameter_mm > 0]

    return DrillCensusReport(
        files=drill_files,
        subset_proofs=subset_proofs,
        equal_file_pairs=equal_pairs,
        raw_sum_hits=sum(f.raw_hit_count for f in drill_files),
        unique_total_hits=len(unique_hits),
        unique_plated_hits=plated_cnt,
        unique_non_plated_hits=non_plated_cnt,
        unique_unknown_plating_hits=unknown_cnt,
        unique_slot_count=slot_cnt,
        min_diameter_mm=min(dias) if dias else None,
        conflicts=conflicts,
        warnings=warnings,
    )


def _decode_gerber_coord(raw: str, int_digits: int, dec_digits: int, scale_mm: float) -> float:
    sign = -1.0 if raw.startswith("-") else 1.0
    digits = raw.lstrip("+-")
    if not digits.isdigit() or len(digits) > int_digits + dec_digits:
        raise ValueError(f"Gerber 坐标 {raw!r} 超出 %FS 位数上限 ({int_digits}.{dec_digits})")
    padded = digits.rjust(int_digits + dec_digits, "0")
    return sign * (int(padded) / (10 ** dec_digits)) * scale_mm


def _aperture_pen_width(shape: str, params_raw: str, scale_mm: float) -> float:
    nums: list[float] = []
    if params_raw:
        for tok in params_raw.split("X"):
            try:
                nums.append(abs(float(tok)) * scale_mm)
            except ValueError:
                pass
    if not nums:
        return 0.0
    if shape == "C":
        return nums[0]
    if shape in ("R", "O") and len(nums) >= 2:
        return min(nums[0], nums[1])
    return nums[0]


def _iter_gerber_commands(text: str) -> list[str]:
    cmds: list[str] = []
    buf: list[str] = []
    in_param = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        for ch in line:
            in_g04_comment = (not in_param) and len(buf) >= 3 and "".join(buf[:3]) == "G04"
            if ch == "%" and not in_g04_comment:
                if in_param:
                    buf.append("%")
                    cmds.append("".join(buf))
                    buf.clear()
                    in_param = False
                else:
                    if buf:
                        cmds.append("".join(buf))
                        buf.clear()
                    buf.append("%")
                    in_param = True
            elif ch == "*" and not in_param:
                buf.append("*")
                cmds.append("".join(buf))
                buf.clear()
            else:
                buf.append(ch)
    if buf:
        cmds.append("".join(buf))
    return cmds


def parse_gerber_summary(filename: str, role: str, text: str) -> GerberFileSummary:
    """Inspect RS-274X headers, apertures, flashes, strokes, and regions by command token."""
    fmt = None
    unit = None
    int_digits: int | None = None
    dec_digits: int | None = None
    flash_count = 0
    draw_count = 0
    move_count = 0
    region_count = 0
    aperture_count = 0
    has_eof = False
    warnings: list[str] = []
    coord_overflow_warned = False
    has_lpc = False
    has_sr = False

    for cmd in _iter_gerber_commands(text):
        if cmd.startswith("G04"):
            continue
        if cmd.startswith("%LPC"):
            has_lpc = True
            continue
        if cmd.startswith("%SR") and cmd != "%SR*%":
            has_sr = True
            continue
        if cmd.startswith("%FS"):
            fmt = cmd.strip("%*")
            m_fs = re.match(r"^%FSLA[XY](\d)(\d)[XY](\d)(\d)\*%$", cmd)
            if m_fs and m_fs.group(1) == m_fs.group(3) and m_fs.group(2) == m_fs.group(4):
                int_digits, dec_digits = int(m_fs.group(1)), int(m_fs.group(2))
            else:
                warnings.append(f"{filename} 包含不支持或 X/Y 不对称的坐标格式指令：{cmd}")
        elif "%MOMM" in cmd:
            unit = "MM"
        elif "%MOIN" in cmd:
            unit = "IN"
        elif cmd.startswith("%ADD"):
            aperture_count += 1
        elif cmd.startswith("%"):
            continue
        elif cmd == "G36*":
            region_count += 1
        elif cmd == "M02*":
            has_eof = True
        else:
            if cmd.startswith(("G74", "G91")):
                warnings.append(f"{filename} 包含未完整建模的指令：{cmd[:16]}")
            if int_digits is not None and dec_digits is not None and not coord_overflow_warned:
                for tok in re.findall(r"[XYIJ]([+-]?\d+)", cmd):
                    if len(tok.lstrip("+-")) > int_digits + dec_digits:
                        warnings.append(
                            f"{filename} 包含超出 %FS({int_digits}.{dec_digits}) 位数上限的坐标：{tok}"
                        )
                        coord_overflow_warned = True
                        break
            if re.search(r"D0?3\*$", cmd):
                flash_count += 1
            elif re.search(r"D0?1\*$", cmd):
                draw_count += 1
            elif re.search(r"D0?2\*$", cmd):
                move_count += 1

    if has_lpc:
        warnings.append(f"{filename} 包含负片极性指令 %LPC，纯结构统计未光栅化负片挖空。")
    if has_sr:
        warnings.append(f"{filename} 包含步进重复指令 %SR，未展开拼板重复图形。")

    return GerberFileSummary(
        filename=filename,
        role=role,
        size_bytes=len(text.encode("utf-8", errors="replace")),
        format_spec=fmt,
        unit=unit,
        flash_count=flash_count,
        draw_count=draw_count,
        move_count=move_count,
        region_count=region_count,
        aperture_count=aperture_count,
        has_eof_m02=has_eof,
        warnings=warnings,
    )


def _sample_arc_points(
    sx: float,
    sy: float,
    ex: float,
    ey: float,
    ci: float,
    cj: float,
    cw: bool,
    steps: int = 24,
) -> list[tuple[float, float]]:
    cx = sx + ci
    cy = sy + cj
    r = math.hypot(ci, cj)
    if r <= 1e-6:
        return [(ex, ey)]
    a1 = math.atan2(sy - cy, sx - cx)
    a2 = math.atan2(ey - cy, ex - cx)
    if cw:
        delta = a2 - a1
        if delta >= 0:
            delta -= 2.0 * math.pi
        if abs(sx - ex) <= 1e-4 and abs(sy - ey) <= 1e-4:
            delta = -2.0 * math.pi
    else:
        delta = a2 - a1
        if delta <= 0:
            delta += 2.0 * math.pi
        if abs(sx - ex) <= 1e-4 and abs(sy - ey) <= 1e-4:
            delta = 2.0 * math.pi

    angles: list[float] = [a1 + delta * (k / steps) for k in range(1, steps + 1)]
    lo = min(a1, a1 + delta)
    hi = max(a1, a1 + delta)
    for base in (0.0, 0.5 * math.pi, math.pi, 1.5 * math.pi):
        for k in (-2, -1, 0, 1, 2):
            cand = base + k * 2.0 * math.pi
            if lo + 1e-9 < cand < hi - 1e-9:
                angles.append(cand)
    angles.sort(reverse=cw)
    return [(cx + r * math.cos(ang), cy + r * math.sin(ang)) for ang in angles]


def parse_gerber_outline(filename: str, text: str) -> OutlineReport:
    """Parse board outline Gerber following Ucamco §6.5 (centerline is nominal board boundary)."""
    int_digits: int | None = None
    dec_digits: int | None = None
    scale_mm: float | None = None
    unit: str | None = None
    apertures_mm: dict[str, float] = {}
    current_aperture: str | None = None
    cur_x: float | None = None
    cur_y: float | None = None
    interp_mode = "G01"  # G01 | G02 | G03

    subpaths: list[list[tuple[float, float]]] = []
    current_path: list[tuple[float, float]] = []
    pen_widths_used: list[float] = []
    stroke_count = 0
    warnings: list[str] = []

    for cmd in _iter_gerber_commands(text):
        if not cmd or cmd.startswith("G04"):
            continue
        m_fs = re.match(r"^%FSLA[XY](\d)(\d)[XY](\d)(\d)\*%$", cmd)
        if m_fs:
            if m_fs.group(1) != m_fs.group(3) or m_fs.group(2) != m_fs.group(4):
                raise ValueError(f"板框文件 {filename} 的 X/Y 坐标格式位数不一致：{cmd}")
            int_digits, dec_digits = int(m_fs.group(1)), int(m_fs.group(2))
            continue
        if cmd.startswith("%FS"):
            raise ValueError(f"板框文件 {filename} 使用了不支持的坐标格式指令：{cmd}")
        if cmd == "%MOMM*%":
            unit = "MM"
            scale_mm = 1.0
            continue
        if cmd == "%MOIN*%":
            unit = "IN"
            scale_mm = 25.4
            continue
        m_add = re.match(r"^%ADD(\d+)([A-Za-z_][A-Za-z0-9_]*)(?:,([^*]*))?\*%$", cmd)
        if m_add:
            if scale_mm is None:
                scale_mm = 1.0
            dcode = f"D{m_add.group(1)}"
            apertures_mm[dcode] = _aperture_pen_width(m_add.group(2), m_add.group(3) or "", scale_mm)
            continue
        if cmd.startswith("%"):
            continue

        if cmd in ("G74*", "G91*") or cmd.startswith(("G74", "G91")):
            raise ValueError(f"板框文件 {filename} 使用了不支持的指令（单象限/增量模式）：{cmd}")

        if cmd in ("G75*", "G90*", "M02*"):
            continue

        m_ap = re.match(r"^(?:G54)?(D\d+)\*$", cmd)
        if m_ap and m_ap.group(1) not in ("D01", "D1", "D02", "D2", "D03", "D3"):
            current_aperture = m_ap.group(1)
            continue

        if cmd.startswith("G01"):
            interp_mode = "G01"
        elif cmd.startswith("G02"):
            interp_mode = "G02"
        elif cmd.startswith("G03"):
            interp_mode = "G03"

        if "X" in cmd or "Y" in cmd or "I" in cmd or "J" in cmd:
            if int_digits is None or dec_digits is None or scale_mm is None or unit is None:
                raise ValueError(f"板框文件 {filename} 在坐标前缺少明确的 %FSLA 或 %MO 单位声明")
            prev_x, prev_y = cur_x, cur_y
            mx = re.search(r"X([+-]?\d+)", cmd)
            my = re.search(r"Y([+-]?\d+)", cmd)
            mi = re.search(r"I([+-]?\d+)", cmd)
            mj = re.search(r"J([+-]?\d+)", cmd)
            md = re.search(r"D0?([123])\*$", cmd)
            if mx:
                cur_x = _decode_gerber_coord(mx.group(1), int_digits, dec_digits, scale_mm)
            if my:
                cur_y = _decode_gerber_coord(my.group(1), int_digits, dec_digits, scale_mm)
            d_op = f"D0{md.group(1)}" if md else "D01"
            if cur_x is not None and cur_y is not None:
                if d_op == "D02":
                    if len(current_path) >= 2:
                        subpaths.append(current_path)
                    current_path = [(cur_x, cur_y)]
                elif d_op == "D01":
                    if not current_path and prev_x is not None and prev_y is not None:
                        current_path = [(prev_x, prev_y)]
                    if not current_path:
                        current_path = [(cur_x, cur_y)]
                    if interp_mode in ("G02", "G03") and (mi or mj) and prev_x is not None and prev_y is not None:
                        ci = _decode_gerber_coord(mi.group(1), int_digits, dec_digits, scale_mm) if mi else 0.0
                        cj = _decode_gerber_coord(mj.group(1), int_digits, dec_digits, scale_mm) if mj else 0.0
                        current_path.extend(
                            _sample_arc_points(prev_x, prev_y, cur_x, cur_y, ci, cj, cw=(interp_mode == "G02"))
                        )
                    else:
                        current_path.append((cur_x, cur_y))
                    stroke_count += 1
                    if current_aperture in apertures_mm:
                        pen_widths_used.append(apertures_mm[current_aperture])

    if len(current_path) >= 2:
        subpaths.append(current_path)

    if not subpaths:
        raise ValueError(f"板框文件 {filename} 未解析到有效闭合矢量绘制路径")

    all_pts = [pt for sp in subpaths for pt in sp]
    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    cl_w = max_x - min_x
    cl_h = max_y - min_y
    pen_w = max(pen_widths_used) if pen_widths_used else (max(apertures_mm.values()) if apertures_mm else 0.0)

    unclosed = [
        idx + 1
        for idx, sp in enumerate(subpaths)
        if math.hypot(sp[0][0] - sp[-1][0], sp[0][1] - sp[-1][1]) > 0.05
    ]
    closed = len(unclosed) == 0
    if not closed:
        warnings.append(f"板框子路径 {unclosed} 未闭合（首尾间距 >0.05mm），存在断边或开槽异常。")
    if len(subpaths) > 1:
        warnings.append(f"板框包含 {len(subpaths)} 个独立轮廓子路径（含内部镂空槽或拼板，请注意免费券/锣槽费规则）。")

    return OutlineReport(
        filename=filename,
        unit=unit or "MM",
        pen_width_mm=round(pen_w, 4),
        min_x_mm=round(min_x, 4),
        max_x_mm=round(max_x, 4),
        min_y_mm=round(min_y, 4),
        max_y_mm=round(max_y, 4),
        centerline_width_mm=round(cl_w, 4),
        centerline_height_mm=round(cl_h, 4),
        nominal_width_mm=round(cl_w, 4),
        nominal_height_mm=round(cl_h, 4),
        ink_outer_width_mm=round(cl_w + pen_w, 4),
        ink_outer_height_mm=round(cl_h + pen_w, 4),
        stroke_count=stroke_count,
        subpath_count=len(subpaths),
        closed_loop=closed,
        warnings=warnings,
    )


def check_jlc_free_envelope(outline: OutlineReport | None, copper_layers: int) -> dict[str, Any]:
    """Delegate to shared JLCPCB free-prototype policy evaluation."""
    if outline is None:
        return evaluate_jlc_free_envelope(None, None, copper_layers)
    return evaluate_jlc_free_envelope(
        outline.nominal_width_mm,
        outline.nominal_height_mm,
        copper_layers,
        has_internal_cutouts=outline.subpath_count > 1,
        has_closed_outline=outline.closed_loop,
    )


def _read_tabular_export(file_path: Path) -> tuple[str, str, list[dict[str, str]]]:
    raw = file_path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        enc = "utf-16"
        text = raw.decode(enc)
    elif len(raw) >= 4 and raw[1:2] == b"\x00" and raw[3:4] == b"\x00":
        enc = "utf-16-le"
        text = raw.decode(enc)
    elif raw.startswith(b"\xef\xbb\xbf"):
        enc = "utf-8-sig"
        text = raw.decode(enc)
    else:
        try:
            enc = "utf-8"
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            enc = "gb18030"
            text = raw.decode("gb18030", errors="replace")

    lines = [ln for ln in text.splitlines() if ln.strip()]
    first_line = lines[0] if lines else ""
    delimiter = "\t" if first_line.count("\t") > first_line.count(",") else ","
    reader = csv.DictReader(io.StringIO("\n".join(lines)), delimiter=delimiter)
    rows = [dict(r) for r in reader]
    return enc, delimiter, rows


def _expand_designator_token(token: str) -> list[str]:
    t = token.strip().upper()
    m = re.match(r"^([A-Z_]+)(\d+)\s*-\s*([A-Z_]*)(\d+)$", t)
    if m and (not m.group(3) or m.group(3) == m.group(1)):
        prefix = m.group(1)
        start, end = int(m.group(2)), int(m.group(4))
        if 0 <= end - start <= 200:
            return [f"{prefix}{n}" for n in range(start, end + 1)]
    return [t] if t else []


def _extract_designators_from_rows(rows: list[dict[str, str]]) -> tuple[set[str], list[str]]:
    if not rows:
        return set(), []
    sample_keys = list(rows[0].keys())
    des_key = None
    for k in sample_keys:
        kl = (k or "").strip().lower()
        if kl in ("designator", "designators", "ref", "reference", "位号", "位号(designator)") or kl.startswith("位号("):
            des_key = k
            break
    if des_key is None:
        return set(), []
    found: set[str] = set()
    dups: set[str] = set()
    for row in rows:
        val = (row.get(des_key) or "").strip()
        if not val:
            continue
        for chunk in re.split(r"[,;\s]+", val):
            for expanded in _expand_designator_token(chunk):
                if expanded in found:
                    dups.add(expanded)
                found.add(expanded)
    return found, sorted(dups)


def reconcile_bom_cpl(
    kind: str,
    file_path: Path,
    snap: ProjectSnapshot | None,
) -> BomCplReconcileReport:
    if not file_path.is_file():
        raise FileNotFoundError(f"{kind} 文件不存在：{file_path}")
    enc, delim, rows = _read_tabular_export(file_path)
    file_refs, dup_refs = _extract_designators_from_rows(rows)
    warnings: list[str] = []
    if not rows:
        warnings.append(f"{kind} 文件 {file_path.name} 数据行为空。")
    elif not file_refs:
        warnings.append(f"{kind} 文件 {file_path.name} 未识别到 Designator/位号 列。")
    if dup_refs:
        warnings.append(f"{kind} 文件 {file_path.name} 存在重复位号：{dup_refs[:12]}")

    missing: list[str] = []
    extra: list[str] = []
    extra_dnp: list[str] = []
    if snap is not None:
        sch_by_des = {c.designator.upper(): c for c in snap.sch_components if c.designator}
        active_refs: set[str] = set()
        dnp_refs: set[str] = set()
        for c in snap.components:
            des = (c.designator or "").upper()
            if not des or re.match(r"^(?:TP|MH)\d*$|^H\d+$", des):
                continue
            sc = sch_by_des.get(des)
            if c.dnp or c.exclude_from_bom or (sc and (sc.dnp or sc.exclude_from_bom)):
                dnp_refs.add(des)
                continue
            active_refs.add(des)
        missing = sorted(active_refs - file_refs)
        extra_all = file_refs - active_refs
        extra_dnp = sorted(extra_all & dnp_refs)
        extra = sorted(extra_all - dnp_refs)

    return BomCplReconcileReport(
        kind=kind,
        file_path=file_path.resolve().as_posix(),
        encoding=enc,
        delimiter="TAB" if delim == "\t" else delim,
        row_count=len(rows),
        designator_count=len(file_refs),
        duplicate_designators=dup_refs,
        missing_from_file=missing,
        extra_in_file=extra,
        extra_dnp_in_file=extra_dnp,
        warnings=warnings,
    )


def _make_project_drill_hit(
    cx: float,
    cy: float,
    hw: float,
    hh: float,
    hole_type: str | None,
    angle_deg: float,
) -> DrillHit:
    is_slot = (hole_type or "").upper() == "SLOT" or (hh > 0 and abs(hw - hh) > 0.05)
    if not is_slot:
        return DrillHit(x_mm=cx, y_mm=cy, diameter_mm=float(hw), is_slot=False)
    dia = min(hw, hh) if hh > 0 else hw
    slot_len = max(hw, hh)
    half_span = max(0.0, (slot_len - dia) / 2.0)
    theta = angle_deg if hw >= hh else (angle_deg + 90.0)
    dx = half_span * math.cos(math.radians(theta))
    dy = half_span * math.sin(math.radians(theta))
    return DrillHit(
        x_mm=cx,
        y_mm=cy,
        diameter_mm=float(dia),
        is_slot=True,
        start_x_mm=cx - dx,
        start_y_mm=cy - dy,
        end_x_mm=cx + dx,
        end_y_mm=cy + dy,
    )


def _is_finite_pos(val: float | None) -> bool:
    return val is not None and math.isfinite(val) and val > 0.0


def _is_finite_nonneg(val: float | None) -> bool:
    return val is not None and math.isfinite(val) and val >= 0.0


def _find_invalid_project_drills(snap: ProjectSnapshot) -> list[str]:
    invalid: list[str] = []
    for v in snap.vias:
        if not (_is_finite_pos(float(v.hole_mm)) and math.isfinite(v.x_mm) and math.isfinite(v.y_mm)):
            invalid.append(f"VIA({v.via_id}): hole_mm={v.hole_mm}")
    for h in snap.holes:
        is_slot = (h.hole_type or "").upper() == "SLOT"
        w = float(h.width_mm)
        ht = float(h.height_mm)
        if not (
            _is_finite_pos(w)
            and math.isfinite(h.x_mm)
            and math.isfinite(h.y_mm)
            and math.isfinite(h.angle_deg)
            and (_is_finite_pos(ht) if is_slot else _is_finite_nonneg(ht))
        ):
            invalid.append(f"HOLE({h.hole_id}): {h.width_mm}x{h.height_mm}")
    all_pads = [pad for comp in snap.components for pad in comp.pads] + list(snap.board_pads)
    for pad in all_pads:
        expects_hole = (pad.layer_id == 12) or (not pad.plated)
        px = pad.hole_x_mm if pad.hole_x_mm is not None else pad.x_mm
        py = pad.hole_y_mm if pad.hole_y_mm is not None else pad.y_mm
        if expects_hole:
            if pad.hole_type is None:
                invalid.append(f"PAD({pad.designator}.{pad.num or pad.pad_id}): missing hole")
                continue
            is_slot = pad.hole_type.upper() == "SLOT"
            hw = pad.hole_width_mm
            hh = pad.hole_height_mm if pad.hole_height_mm is not None else 0.0
            if (
                not _is_finite_pos(hw)
                or not (_is_finite_pos(hh) if is_slot else _is_finite_nonneg(hh))
                or not (math.isfinite(px) and math.isfinite(py) and math.isfinite(pad.angle_deg))
            ):
                invalid.append(f"PAD({pad.designator}.{pad.num or pad.pad_id}): {pad.hole_width_mm}x{pad.hole_height_mm}")
        elif pad.hole_type is not None:
            is_slot = pad.hole_type.upper() == "SLOT"
            hw = pad.hole_width_mm if pad.hole_width_mm is not None else 0.0
            hh = pad.hole_height_mm if pad.hole_height_mm is not None else 0.0
            if (
                not _is_finite_nonneg(hw)
                or not _is_finite_nonneg(hh)
                or (is_slot and (not _is_finite_pos(hw) or not _is_finite_pos(hh)))
            ):
                invalid.append(f"PAD({pad.designator}.{pad.num or pad.pad_id}): {pad.hole_width_mm}x{pad.hole_height_mm}")
    return invalid


def _compute_project_drill_expectations(snap: ProjectSnapshot) -> tuple[list[DrillHit], list[DrillHit]]:
    pth_hits: list[DrillHit] = [
        DrillHit(x_mm=v.x_mm, y_mm=v.y_mm, diameter_mm=float(v.hole_mm), is_slot=False)
        for v in snap.vias
        if _is_finite_pos(float(v.hole_mm)) and math.isfinite(v.x_mm) and math.isfinite(v.y_mm)
    ]
    npth_hits: list[DrillHit] = [
        _make_project_drill_hit(h.x_mm, h.y_mm, float(h.width_mm), float(h.height_mm), h.hole_type, h.angle_deg)
        for h in snap.holes
        if _is_finite_pos(float(h.width_mm)) and math.isfinite(h.x_mm) and math.isfinite(h.y_mm) and math.isfinite(h.angle_deg)
    ]

    all_pads = [pad for comp in snap.components for pad in comp.pads] + list(snap.board_pads)
    for pad in all_pads:
        if not _is_finite_pos(pad.hole_width_mm):
            continue
        px = pad.hole_x_mm if pad.hole_x_mm is not None else pad.x_mm
        py = pad.hole_y_mm if pad.hole_y_mm is not None else pad.y_mm
        if not (math.isfinite(px) and math.isfinite(py)):
            continue
        hw = float(pad.hole_width_mm or 0.0)
        hh = float(pad.hole_height_mm or 0.0) if (pad.hole_height_mm is not None and math.isfinite(pad.hole_height_mm)) else 0.0
        ang = pad.hole_angle_deg if pad.hole_angle_deg is not None else pad.angle_deg
        if not math.isfinite(ang):
            ang = 0.0
        hit = _make_project_drill_hit(px, py, hw, hh, pad.hole_type, ang)
        if pad.plated:
            pth_hits.append(hit)
        else:
            if not any(math.hypot(px - nh.x_mm, py - nh.y_mm) <= 0.05 for nh in npth_hits):
                npth_hits.append(hit)
    return pth_hits, npth_hits


def _dedup_hits(hits: list[DrillHit], tol_mm: float) -> list[DrillHit]:
    out: list[DrillHit] = []
    cell = max(0.05, tol_mm * 2.0)
    grid: dict[tuple[int, int], list[int]] = {}
    for h in hits:
        gx = int(math.floor(h.x_mm / cell))
        gy = int(math.floor(h.y_mm / cell))
        found = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for idx in grid.get((gx + dx, gy + dy), ()):
                    if _hits_match(h, out[idx], tol_mm=tol_mm):
                        found = True
                        break
                if found:
                    break
            if found:
                break
        if not found:
            grid.setdefault((gx, gy), []).append(len(out))
            out.append(h)
    return out


def _project_hit_matches_gerber(
    ph: DrillHit,
    dh: DrillHit,
    dx_off: float,
    dy_off: float,
    pos_tol: float,
    dia_tol: float,
) -> bool:
    if ph.is_slot != dh.is_slot:
        return False
    if not (
        _is_finite_pos(ph.diameter_mm)
        and _is_finite_pos(dh.diameter_mm)
        and math.isfinite(ph.x_mm)
        and math.isfinite(ph.y_mm)
        and math.isfinite(dh.x_mm)
        and math.isfinite(dh.y_mm)
    ):
        return False
    if abs(dh.diameter_mm - ph.diameter_mm) > dia_tol:
        return False
    if ph.is_slot and ph.start_x_mm is not None and ph.end_x_mm is not None:
        sp1 = (ph.start_x_mm + dx_off, ph.start_y_mm + dy_off)  # type: ignore[operator]
        sp2 = (ph.end_x_mm + dx_off, ph.end_y_mm + dy_off)      # type: ignore[operator]
        dp1 = (dh.start_x_mm if dh.start_x_mm is not None else dh.x_mm, dh.start_y_mm if dh.start_y_mm is not None else dh.y_mm)
        dp2 = (dh.end_x_mm if dh.end_x_mm is not None else dh.x_mm, dh.end_y_mm if dh.end_y_mm is not None else dh.y_mm)
        same_dir = math.hypot(sp1[0] - dp1[0], sp1[1] - dp1[1]) <= pos_tol and math.hypot(sp2[0] - dp2[0], sp2[1] - dp2[1]) <= pos_tol
        rev_dir = math.hypot(sp1[0] - dp2[0], sp1[1] - dp2[1]) <= pos_tol and math.hypot(sp2[0] - dp1[0], sp2[1] - dp1[1]) <= pos_tol
        return same_dir or rev_dir
    return math.hypot(dh.x_mm - (ph.x_mm + dx_off), dh.y_mm - (ph.y_mm + dy_off)) <= pos_tol


def _match_project_drills_one_to_one(
    proj_hits: list[DrillHit],
    gerber_hits: list[DrillHit],
    dx_off: float,
    dy_off: float,
    pos_tol: float = 0.15,
    dia_tol: float = 0.05,
) -> int:
    """Maximum-cardinality bipartite 1-to-1 drill matching (handles slot endpoints, diameters, and close-neighbor ambiguity)."""
    if not proj_hits or not gerber_hits:
        return 0
    adj: list[list[int]] = []
    for ph in proj_hits:
        cand: list[tuple[float, int]] = []
        tx, ty = ph.x_mm + dx_off, ph.y_mm + dy_off
        for idx, dh in enumerate(gerber_hits):
            if _project_hit_matches_gerber(ph, dh, dx_off, dy_off, pos_tol, dia_tol):
                cand.append((math.hypot(dh.x_mm - tx, dh.y_mm - ty), idx))
        cand.sort()
        adj.append([idx for _, idx in cand])

    match_g: list[int] = [-1] * len(gerber_hits)

    def _dfs(u: int, visited: list[bool]) -> bool:
        for v in adj[u]:
            if visited[v]:
                continue
            visited[v] = True
            if match_g[v] == -1 or _dfs(match_g[v], visited):
                match_g[v] = u
                return True
        return False

    matched = 0
    for u in range(len(proj_hits)):
        if not adj[u]:
            continue
        if _dfs(u, [False] * len(gerber_hits)):
            matched += 1
    return matched


def verify_gerber_package(
    gerber_path: str | Path,
    project_dir: str | Path | None = None,
    bom_path: str | Path | None = None,
    cpl_path: str | Path | None = None,
    size_tol_mm: float = 0.35,
    drill_tol_mm: float = 0.02,
) -> GerberVerifyReport:
    """Independently parse Gerber/Excellon manufacturing outputs and cross-check against .eprj3."""
    if not math.isfinite(size_tol_mm) or size_tol_mm < 0:
        raise ValueError(f"--size-tol 必须为有限非负数，收到：{size_tol_mm}")
    if not math.isfinite(drill_tol_mm) or drill_tol_mm < 0:
        raise ValueError(f"--drill-tol 必须为有限非负数，收到：{drill_tol_mm}")

    raw_files, src_str, gerber_sha = _load_gerber_inputs(Path(gerber_path))
    snap: ProjectSnapshot | None = parse_eprj3_project(project_dir) if project_dir else None

    file_roles: dict[str, list[str]] = {}
    summaries: list[GerberFileSummary] = []
    drill_reports: list[DrillFileReport] = []
    outline_reports: list[OutlineReport] = []
    findings: list[GerberVerifyFinding] = []
    unsupported_constructs: list[str] = []

    for fname, raw_bytes in raw_files.items():
        text = raw_bytes.decode("utf-8", errors="replace")
        role = classify_gerber_role(fname, text=text)
        file_roles.setdefault(role, []).append(fname)

        if role == "DRILL":
            drep = parse_excellon_text(fname, text)
            drill_reports.append(drep)
            unsupported_constructs.extend(drep.unsupported_constructs)
        elif role != "AUX":
            sm = parse_gerber_summary(fname, role, text)
            summaries.append(sm)
            for w in sm.warnings:
                unsupported_constructs.append(w)
            if role == "OUTLINE":
                try:
                    outline_reports.append(parse_gerber_outline(fname, text))
                except ValueError as exc:
                    findings.append(
                        GerberVerifyFinding(
                            rule_id="GERBER_OUTLINE",
                            severity="BLOCK",
                            message=str(exc),
                            target=fname,
                        )
                    )

    for single_role in ("TOP_COPPER", "BOTTOM_COPPER", "TOP_MASK", "BOTTOM_MASK", "OUTLINE"):
        if len(file_roles.get(single_role, [])) > 1:
            findings.append(
                GerberVerifyFinding(
                    rule_id="GERBER_DUPLICATE_ROLE",
                    severity="BLOCK",
                    message=f"制造包中 {single_role} 出现多个候选文件 {file_roles[single_role]}，存在混入旧版导出风险。",
                    target=single_role,
                    measured=file_roles[single_role],
                )
            )

    expected_copper_from_proj: int | None = None
    invalid_proj_drills: list[str] = []
    if snap is not None:
        if snap.parse_errors or snap.replay_conflicts or snap.unresolved_footprints:
            detail_parts = []
            if snap.parse_errors:
                detail_parts.append(f"parse_errors={snap.parse_errors[:4]}")
            if snap.replay_conflicts:
                detail_parts.append(f"replay_conflicts={snap.replay_conflicts[:4]}")
            if snap.unresolved_footprints:
                detail_parts.append(f"unresolved_footprints={snap.unresolved_footprints[:8]}")
            findings.append(
                GerberVerifyFinding(
                    rule_id="PROJECT_INTEGRITY",
                    severity="INCOMPLETE",
                    message=f"源 .eprj3 工程存在解析错误、票据冲突或未解析封装：{'；'.join(detail_parts)}",
                    target=snap.project_name,
                )
            )
        expected_copper_from_proj = sum(
            1
            for lyr in snap.layers.values()
            if lyr.use and lyr.layer_type in ("TOP", "BOTTOM", "SIGNAL", "PLANE")
        )

    is_single_layer = expected_copper_from_proj == 1
    required_roles: list[tuple[str, str]] = [
        ("TOP_COPPER", "顶层铜箔 (GTL)"),
        ("TOP_MASK", "顶层阻焊 (GTS)"),
        ("OUTLINE", "板框层 (GKO/GM1)"),
        ("DRILL", "Excellon 钻孔文件 (DRL)"),
    ]
    if not is_single_layer:
        required_roles.extend(
            [
                ("BOTTOM_COPPER", "底层铜箔 (GBL)"),
                ("BOTTOM_MASK", "底层阻焊 (GBS)"),
            ]
        )

    for required_role, label in required_roles:
        if not file_roles.get(required_role):
            findings.append(
                GerberVerifyFinding(
                    rule_id="GERBER_MISSING_LAYER",
                    severity="BLOCK",
                    message=f"制造包缺少必选文件：{label}",
                    target=required_role,
                )
            )

    # Reject empty or malformed manufacturing layers (missing %FS/%MO/M02 or strokes/flashes without %ADD)
    for sm in summaries:
        if sm.role in ("TOP_COPPER", "BOTTOM_COPPER", "INNER_COPPER", "TOP_MASK", "BOTTOM_MASK", "OUTLINE"):
            malformed_reasons: list[str] = []
            if not sm.format_spec:
                malformed_reasons.append("缺少 %FS 坐标格式")
            if not sm.unit:
                malformed_reasons.append("缺少 %MO 单位声明")
            if not sm.has_eof_m02:
                malformed_reasons.append("缺少 M02* 结束标记")
            if (sm.flash_count + sm.draw_count > 0) and sm.aperture_count == 0:
                malformed_reasons.append("存在 D01/D03 绘制但缺少 %ADD 光圈定义")
            if malformed_reasons:
                findings.append(
                    GerberVerifyFinding(
                        rule_id="GERBER_MALFORMED_LAYER",
                        severity="BLOCK",
                        message=f"制造层 {sm.filename} 结构不完整或疑似截断（{'、'.join(malformed_reasons)}）。",
                        target=sm.filename,
                    )
                )
        if sm.role in ("TOP_COPPER", "BOTTOM_COPPER", "INNER_COPPER"):
            if sm.flash_count + sm.draw_count + sm.region_count == 0:
                findings.append(
                    GerberVerifyFinding(
                        rule_id="GERBER_EMPTY_COPPER",
                        severity="BLOCK",
                        message=f"铜箔层 {sm.filename} 未检测到任何有效图形指令（0 flash / 0 draw / 0 region），疑似空导出。",
                        target=sm.filename,
                    )
                )

    copper_layers = (
        (1 if file_roles.get("TOP_COPPER") else 0)
        + (1 if file_roles.get("BOTTOM_COPPER") else 0)
        + len(file_roles.get("INNER_COPPER", []))
    )

    # Mask check per side: recognize D03 flash, D01 draw, and G36 polygon region
    top_mask_ops = sum(s.flash_count + s.draw_count + s.region_count for s in summaries if s.role == "TOP_MASK")
    bot_mask_ops = sum(s.flash_count + s.draw_count + s.region_count for s in summaries if s.role == "BOTTOM_MASK")
    if file_roles.get("TOP_MASK") and top_mask_ops == 0:
        has_top_pads = (
            snap is None
            or any((not c.dnp) and any(p.layer_id in (1, 12) for p in c.pads) for c in snap.components)
            or any(p.layer_id in (1, 12) for p in snap.board_pads)
        )
        if has_top_pads:
            findings.append(
                GerberVerifyFinding(
                    rule_id="GERBER_MASK_EMPTY",
                    severity="BLOCK",
                    message="顶层阻焊 (GTS) 无任何开窗图形，存在绿油全封死顶层焊盘风险。",
                    target="TOP_MASK",
                )
            )
    if file_roles.get("BOTTOM_MASK") and bot_mask_ops == 0:
        has_bot_pads = (
            snap is None
            or any((not c.dnp) and any(p.layer_id in (2, 12) for p in c.pads) for c in snap.components)
            or any(p.layer_id in (2, 12) for p in snap.board_pads)
        )
        if has_bot_pads:
            findings.append(
                GerberVerifyFinding(
                    rule_id="GERBER_MASK_EMPTY",
                    severity="BLOCK",
                    message="底层阻焊 (GBS) 无任何开窗图形，存在绿油全封死底层焊盘/通孔风险。",
                    target="BOTTOM_MASK",
                )
            )

    drill_census = build_drill_census(drill_reports, tol_mm=drill_tol_mm)
    for cf in drill_census.conflicts:
        findings.append(GerberVerifyFinding("GERBER_DRILL_CONFLICT", "BLOCK", cf, target="DRILL"))
    if drill_census.unique_unknown_plating_hits > 0:
        findings.append(
            GerberVerifyFinding(
                rule_id="GERBER_DRILL_PLATING_UNDECLARED",
                severity="INCOMPLETE",
                message=f"制造包包含 {drill_census.unique_unknown_plating_hits} 个缺少 `;TYPE=PLATED` / `;TYPE=NON_PLATED` 声明的钻孔，无法归类完成电镀/非镀孔双向对账。",
                target="DRILL",
                measured=drill_census.unique_unknown_plating_hits,
            )
        )
    for df in drill_reports:
        tool_dias = [d for d in df.tools.values() if d > 0]
        eff_min_dia = min(tool_dias) if tool_dias else df.min_diameter_mm
        if eff_min_dia is not None and eff_min_dia < 0.10:
            findings.append(
                GerberVerifyFinding(
                    rule_id="GERBER_DRILL_SIZE_SUSPECT",
                    severity="INCOMPLETE",
                    message=f"钻孔文件 {df.filename} 检出异常极小孔径 {eff_min_dia:.4f} mm (< 0.10 mm)，疑似单位或小数点位数解析异常。",
                    target=df.filename,
                    measured=eff_min_dia,
                )
            )
    for w in drill_census.warnings:
        findings.append(GerberVerifyFinding("GERBER_DRILL_WARNING", "CONDITIONAL_PASS", w, target="DRILL"))

    via_plated = [df for df in drill_reports if df.plating_declared == "PLATED" and df.hits and "VIA" in df.filename.upper()]
    main_pth = [df for df in drill_reports if df.plating_declared == "PLATED" and df.hits and "VIA" not in df.filename.upper()]
    if via_plated and main_pth:
        proven_pairs: set[tuple[str, str]] = {(p.subset_file, p.superset_file) for p in drill_census.subset_proofs}
        for ep in drill_census.equal_file_pairs:
            proven_pairs.add((ep["file_a"], ep["file_b"]))
            proven_pairs.add((ep["file_b"], ep["file_a"]))
        main_names = [m.filename for m in main_pth]
        for vf in via_plated:
            if not any((vf.filename, mf.filename) in proven_pairs for mf in main_pth):
                findings.append(
                    GerberVerifyFinding(
                        rule_id="GERBER_DRILL_VIA_NOT_SUBSET",
                        severity="BLOCK",
                        message=f"电镀过孔钻孔文件 {vf.filename} 不是主镀孔文件 {main_names} 的子集（存在未被主 PTH 覆盖的过孔坐标或孔径，疑似混入错版钻孔文件）。",
                        target=vf.filename,
                    )
                )

    outline_report = outline_reports[0] if outline_reports else None
    if outline_report is not None:
        if not outline_report.closed_loop:
            findings.append(
                GerberVerifyFinding(
                    rule_id="GERBER_OUTLINE_BROKEN",
                    severity="BLOCK",
                    message="板框轮廓存在未闭合缺口（断裂边），无法正常铣边加工。",
                    target=outline_report.filename,
                )
            )
        for ow in outline_report.warnings:
            if "未闭合" not in ow:
                findings.append(
                    GerberVerifyFinding(
                        rule_id="GERBER_OUTLINE_INFO",
                        severity="CONDITIONAL_PASS",
                        message=ow,
                        target=outline_report.filename,
                    )
                )

    for uc in unsupported_constructs:
        findings.append(
            GerberVerifyFinding(
                rule_id="GERBER_UNSUPPORTED_CONSTRUCT",
                severity="INCOMPLETE",
                message=f"制造包包含超出当前零依赖解析器覆盖范围的指令：{uc}",
                target="PARSER_COVERAGE",
            )
        )

    jlc_env = check_jlc_free_envelope(outline_report, copper_layers)
    if not jlc_env.get("eligible_geometry"):
        findings.append(
            GerberVerifyFinding(
                rule_id="JLC_FREE_ENVELOPE",
                severity="INFO",
                message="；".join(jlc_env.get("disqualifiers") or [str(jlc_env.get("reason"))]),
                target="BOARD",
                measured=jlc_env,
            )
        )

    proj_reconcile: dict[str, Any] | None = None
    reconcile_origin_verified = False
    if snap is not None:
        assert expected_copper_from_proj is not None
        invalid_proj_drills = _find_invalid_project_drills(snap)
        if invalid_proj_drills:
            findings.append(
                GerberVerifyFinding(
                    rule_id="PROJECT_DRILL_INVALID",
                    severity="INCOMPLETE",
                    message=f"源 .eprj3 工程存在孔径 <= 0 的非法钻孔/过孔定义，无法完成完整钻孔对账：{invalid_proj_drills[:8]}",
                    target="PROJECT_DRILLS",
                    measured=len(invalid_proj_drills),
                )
            )
        project_drills_complete = (not invalid_proj_drills) and (not snap.unresolved_footprints)
        proj_pth_hits, proj_npth_hits = _compute_project_drill_expectations(snap)
        proj_pth = len(proj_pth_hits)
        proj_npth = len(proj_npth_hits)
        proj_bbox = snap.board_bbox_mm
        proj_w = round(proj_bbox[2] - proj_bbox[0], 4) if proj_bbox else None
        proj_h = round(proj_bbox[3] - proj_bbox[1], 4) if proj_bbox else None

        # Bidirectional coordinate alignment check: align by outline origin & strictly match 1-to-1 by (x, y, dia, is_slot)
        matched_pth_coords = 0
        matched_npth_coords = 0
        unmatched_gerber_pth: int | None = None
        unmatched_gerber_npth: int | None = None
        dia_tol = max(0.05, drill_tol_mm)
        if project_drills_complete and proj_bbox and outline_report and drill_census.files:
            reconcile_origin_verified = True
            dx_off = outline_report.min_x_mm - proj_bbox[0]
            dy_off = outline_report.min_y_mm - proj_bbox[1]
            dedup_plated = _dedup_hits(
                [h for df in drill_census.files if df.plating_declared == "PLATED" for h in df.hits],
                tol_mm=drill_tol_mm,
            )
            dedup_non_plated = _dedup_hits(
                [h for df in drill_census.files if df.plating_declared == "NON_PLATED" for h in df.hits],
                tol_mm=drill_tol_mm,
            )
            matched_pth_coords = _match_project_drills_one_to_one(
                proj_pth_hits, dedup_plated, dx_off, dy_off, pos_tol=0.15, dia_tol=dia_tol
            )
            matched_npth_coords = _match_project_drills_one_to_one(
                proj_npth_hits, dedup_non_plated, dx_off, dy_off, pos_tol=0.15, dia_tol=dia_tol
            )
            unmatched_gerber_pth = max(0, len(dedup_plated) - matched_pth_coords)
            unmatched_gerber_npth = max(0, len(dedup_non_plated) - matched_npth_coords)
        elif proj_bbox is None or outline_report is None:
            findings.append(
                GerberVerifyFinding(
                    rule_id="RECONCILE_NO_ORIGIN",
                    severity="INCOMPLETE",
                    message="缺少源工程板框边界或 Gerber 板框解析结果，无法建立统一坐标原点完成双向 1-to-1 钻孔与尺寸对齐。",
                    target="OUTLINE",
                )
            )

        proj_reconcile = {
            "project_name": snap.project_name,
            "project_tree_sha256": snap.project_tree_sha256,
            "gerber_sha256": gerber_sha,
            "project_copper_layers": expected_copper_from_proj,
            "gerber_copper_layers": copper_layers,
            "project_size_mm": [proj_w, proj_h] if proj_w is not None and proj_h is not None else None,
            "gerber_nominal_size_mm": (
                [outline_report.nominal_width_mm, outline_report.nominal_height_mm] if outline_report else None
            ),
            "project_expected_pth": proj_pth,
            "gerber_unique_plated_drills": drill_census.unique_plated_hits,
            "matched_pth_coordinates": matched_pth_coords,
            "unmatched_gerber_pth": unmatched_gerber_pth,
            "project_expected_npth": proj_npth,
            "gerber_unique_non_plated_drills": drill_census.unique_non_plated_hits,
            "matched_npth_coordinates": matched_npth_coords,
            "unmatched_gerber_npth": unmatched_gerber_npth,
        }

        if expected_copper_from_proj != copper_layers:
            findings.append(
                GerberVerifyFinding(
                    rule_id="RECONCILE_COPPER_LAYERS",
                    severity="BLOCK",
                    message=f"Gerber 铜层数 ({copper_layers}) 与 .eprj3 活跃铜层数 ({expected_copper_from_proj}) 不一致！",
                    target="COPPER_LAYERS",
                    measured=copper_layers,
                    expected=expected_copper_from_proj,
                )
            )

        if outline_report and proj_w is not None and proj_h is not None:
            dw = abs(outline_report.nominal_width_mm - proj_w)
            dh = abs(outline_report.nominal_height_mm - proj_h)
            if dw > size_tol_mm or dh > size_tol_mm:
                findings.append(
                    GerberVerifyFinding(
                        rule_id="RECONCILE_OUTLINE_SIZE",
                        severity="BLOCK",
                        message=(
                            f"Gerber 板框中心线 ({outline_report.nominal_width_mm:.2f}x{outline_report.nominal_height_mm:.2f} mm) "
                            f"与 .eprj3 ({proj_w:.2f}x{proj_h:.2f} mm) 偏差超过 {size_tol_mm} mm！"
                        ),
                        target="OUTLINE",
                        measured=[outline_report.nominal_width_mm, outline_report.nominal_height_mm],
                        expected=[proj_w, proj_h],
                    )
                )

        if project_drills_complete and drill_census.unique_plated_hits < proj_pth:
            findings.append(
                GerberVerifyFinding(
                    rule_id="RECONCILE_DRILL_PTH",
                    severity="BLOCK",
                    message=(
                        f"Gerber 去重镀孔数 ({drill_census.unique_plated_hits}) 少于 .eprj3 期望镀孔总数 ({proj_pth})，"
                        "存在漏导出过孔或通孔焊盘钻孔风险。"
                    ),
                    target="DRILL_PTH",
                    measured=drill_census.unique_plated_hits,
                    expected=proj_pth,
                )
            )
        elif project_drills_complete and drill_census.unique_plated_hits > proj_pth:
            findings.append(
                GerberVerifyFinding(
                    rule_id="RECONCILE_DRILL_PTH",
                    severity="CONDITIONAL_PASS",
                    message=f"Gerber 去重镀孔数 ({drill_census.unique_plated_hits}) 多于 .eprj3 估算 PTH ({proj_pth})，请核对多余孔。",
                    target="DRILL_PTH",
                    measured=drill_census.unique_plated_hits,
                    expected=proj_pth,
                )
            )

        if project_drills_complete and proj_pth > 0 and outline_report and proj_bbox and matched_pth_coords < proj_pth:
            findings.append(
                GerberVerifyFinding(
                    rule_id="RECONCILE_DRILL_COORDS",
                    severity="BLOCK",
                    message=(
                        f"按板框对齐与孔径/槽型严格 1-to-1 核对后，仅 {matched_pth_coords}/{proj_pth} 个 .eprj3 镀孔在 Gerber 钻孔中找到匹配，"
                        "疑似导出错版、坐标偏移或孔径错配。"
                    ),
                    target="DRILL_PTH",
                    measured=matched_pth_coords,
                    expected=proj_pth,
                )
            )

        if project_drills_complete and drill_census.unique_non_plated_hits < proj_npth:
            findings.append(
                GerberVerifyFinding(
                    rule_id="RECONCILE_DRILL_NPTH",
                    severity="BLOCK",
                    message=(
                        f"Gerber 去重非镀孔数 ({drill_census.unique_non_plated_hits}) 少于 .eprj3 非镀孔数 ({proj_npth})，"
                        "存在漏导出 NPTH 安装孔/定位孔文件风险！"
                    ),
                    target="DRILL_NPTH",
                    measured=drill_census.unique_non_plated_hits,
                    expected=proj_npth,
                )
            )

        if project_drills_complete and proj_npth > 0 and outline_report and proj_bbox and matched_npth_coords < proj_npth:
            findings.append(
                GerberVerifyFinding(
                    rule_id="RECONCILE_NPTH_COORDS",
                    severity="BLOCK",
                    message=(
                        f"按板框对齐与孔径/槽型严格 1-to-1 核对后，仅 {matched_npth_coords}/{proj_npth} 个 .eprj3 非镀孔在 Gerber 钻孔中找到匹配，"
                        "存在 NPTH 定位孔移位或错径风险！"
                    ),
                    target="DRILL_NPTH",
                    measured=matched_npth_coords,
                    expected=proj_npth,
                )
            )

        if project_drills_complete and reconcile_origin_verified and unmatched_gerber_pth is not None and unmatched_gerber_pth > 0:
            findings.append(
                GerberVerifyFinding(
                    rule_id="RECONCILE_DRILL_EXTRA_PTH",
                    severity="BLOCK",
                    message=(
                        f"双向 1-to-1 核对发现 Gerber 镀孔文件存在 {unmatched_gerber_pth} 个源 .eprj3 中找不到的多余镀孔，"
                        "疑似混入旧版/拼板钻孔文件或孔径不一致！"
                    ),
                    target="DRILL_PTH",
                    measured=unmatched_gerber_pth,
                    expected=0,
                )
            )

        if project_drills_complete and reconcile_origin_verified and unmatched_gerber_npth is not None and unmatched_gerber_npth > 0:
            findings.append(
                GerberVerifyFinding(
                    rule_id="RECONCILE_DRILL_EXTRA_NPTH",
                    severity="BLOCK",
                    message=(
                        f"双向 1-to-1 核对发现 Gerber 非镀孔文件存在 {unmatched_gerber_npth} 个源 .eprj3 中找不到的多余 NPTH 孔，"
                        "疑似混入额外机械孔或未建模孔位！"
                    ),
                    target="DRILL_NPTH",
                    measured=unmatched_gerber_npth,
                    expected=0,
                )
            )
    else:
        findings.append(
            GerberVerifyFinding(
                rule_id="GERBER_NO_PROJECT_BASELINE",
                severity="CONDITIONAL_PASS",
                message="未提供 --project .eprj3 基线，本次仅执行制造包独立结构校验，未核对跨文件工程一致性。",
                target="BOARD",
            )
        )

    bom_rep: BomCplReconcileReport | None = None
    if bom_path:
        bom_rep = reconcile_bom_cpl("BOM", Path(bom_path), snap)
        for w in bom_rep.warnings:
            findings.append(GerberVerifyFinding("BOM_FORMAT", "CONDITIONAL_PASS", w, target="BOM"))
        if bom_rep.row_count == 0 or not bom_rep.designator_count:
            findings.append(GerberVerifyFinding("RECONCILE_BOM_EMPTY", "BLOCK", "BOM 文件为空或缺少位号列。", target="BOM"))
        if bom_rep.duplicate_designators:
            findings.append(
                GerberVerifyFinding(
                    "RECONCILE_BOM_DUPLICATE",
                    "CONDITIONAL_PASS",
                    f"BOM 存在重复位号：{bom_rep.duplicate_designators[:12]}",
                    target="BOM",
                )
            )
        if bom_rep.missing_from_file:
            findings.append(
                GerberVerifyFinding(
                    "RECONCILE_BOM_MISSING",
                    "BLOCK",
                    f"BOM 缺失工程中的活跃器件：{', '.join(bom_rep.missing_from_file[:12])}",
                    target="BOM",
                    measured=bom_rep.missing_from_file,
                )
            )
        if bom_rep.extra_dnp_in_file:
            findings.append(
                GerberVerifyFinding(
                    "RECONCILE_BOM_DNP_CONFLICT",
                    "BLOCK",
                    f"BOM 误将工程标记为 DNP 的器件列入贴装：{bom_rep.extra_dnp_in_file}",
                    target="BOM",
                )
            )
        if bom_rep.extra_in_file:
            findings.append(
                GerberVerifyFinding(
                    "RECONCILE_BOM_EXTRA",
                    "CONDITIONAL_PASS",
                    f"BOM 包含工程活跃清单之外的位号（疑似旧版 BOM 或未清理器件）：{bom_rep.extra_in_file[:12]}",
                    target="BOM",
                    measured=bom_rep.extra_in_file,
                )
            )

    cpl_rep: BomCplReconcileReport | None = None
    if cpl_path:
        cpl_rep = reconcile_bom_cpl("CPL", Path(cpl_path), snap)
        for w in cpl_rep.warnings:
            findings.append(GerberVerifyFinding("CPL_FORMAT", "CONDITIONAL_PASS", w, target="CPL"))
        if cpl_rep.row_count == 0 or not cpl_rep.designator_count:
            findings.append(GerberVerifyFinding("RECONCILE_CPL_EMPTY", "BLOCK", "CPL 文件为空或缺少位号列。", target="CPL"))
        if cpl_rep.missing_from_file:
            findings.append(
                GerberVerifyFinding(
                    "RECONCILE_CPL_MISSING",
                    "CONDITIONAL_PASS",
                    f"CPL 坐标文件缺失工程器件：{', '.join(cpl_rep.missing_from_file[:12])}",
                    target="CPL",
                    measured=cpl_rep.missing_from_file,
                )
            )
        if cpl_rep.extra_dnp_in_file or cpl_rep.extra_in_file:
            findings.append(
                GerberVerifyFinding(
                    "RECONCILE_CPL_EXTRA",
                    "CONDITIONAL_PASS",
                    f"CPL 包含多余或 DNP 器件：{cpl_rep.extra_dnp_in_file + cpl_rep.extra_in_file}",
                    target="CPL",
                )
            )

    if any(f.severity == "BLOCK" for f in findings):
        verdict = "BLOCK"
    elif any(f.severity == "INCOMPLETE" for f in findings):
        verdict = "INCOMPLETE"
    elif any(f.severity == "CONDITIONAL_PASS" for f in findings):
        verdict = "CONDITIONAL_PASS"
    else:
        verdict = "PASS"

    reconcile_verified = bool(
        snap is not None
        and reconcile_origin_verified
        and not snap.parse_errors
        and not snap.replay_conflicts
        and not snap.unresolved_footprints
        and not invalid_proj_drills
        and not unsupported_constructs
        and not drill_census.conflicts
        and drill_census.unique_unknown_plating_hits == 0
    )
    fact_grades = {
        "layer_and_drill_census": (
            "VERIFIED"
            if (
                not unsupported_constructs
                and drill_census.unique_unknown_plating_hits == 0
                and not drill_census.conflicts
                and not drill_census.warnings
            )
            else "UNVERIFIED"
        ),
        "outline_dimensions": "COMPUTED" if outline_report else "UNVERIFIED",
        "project_reconciliation": "VERIFIED" if reconcile_verified else "UNVERIFIED",
        "jlc_free_envelope": "ESTIMATE",
        "copper_connectivity_and_raster": "UNVERIFIED",
    }

    return GerberVerifyReport(
        source_path=src_str,
        gerber_sha256=gerber_sha,
        verdict=verdict,
        copper_layers=copper_layers,
        file_roles=file_roles,
        files=summaries,
        outline=outline_report,
        drill_census=drill_census,
        jlc_free_envelope=jlc_env,
        project_reconciliation=proj_reconcile,
        bom_reconcile=bom_rep,
        cpl_reconcile=cpl_rep,
        unsupported_constructs=sorted(set(unsupported_constructs)),
        fact_grades=fact_grades,
        findings=findings,
        blind_spots=list(DEFAULT_BLIND_SPOTS),
    )
