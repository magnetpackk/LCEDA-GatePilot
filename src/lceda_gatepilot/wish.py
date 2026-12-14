"""S0-S2 许愿式需求澄清、非专业白话多方案对比、器件优选与 S0-S8 状态机引擎。"""

from __future__ import annotations

import importlib.resources as pkg_resources
import json
import math
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .autofix import GATEPILOT_MARKER

ALLOWED_POWER_MODES = ("usb", "battery", "dual")
ALLOWED_WIRELESS_MODES = ("wifi", "ble", "none")
ALLOWED_SKILL_LEVELS = ("beginner", "intermediate", "smt")
ALLOWED_HOLE_TYPES = ("m2", "m3", "none")
ALLOWED_OPTIONS = ("economy", "balanced", "compact")

STAGES_DEFINITION: tuple[tuple[str, str, str], ...] = (
    ("S0", "需求许愿与边界澄清", "用大白话锁定供电、无线、交互、尺寸、预算与焊接能力"),
    ("S1", "多方案白话对比与拍板", "给出经济版/均衡版/精致版对比卡，由用户拍板选型"),
    ("S2", "关键器件选型与可采购预检", "提前核验立创 C 料号与手工焊接/SMT 分工，避免画完买不到或焊不了"),
    ("S3", "原理图规划与起步工程生成", "生成电源树/引脚规划蓝图与通过 format validate 校验的 .eprj3 工程"),
    ("S4", "PCB 机电前置设计与投板门禁", "完成 G1-G5 扩展 DFM 质检、隔离改版修复与多模型交叉盲审"),
    ("S5", "一键下单采购包与打样参数卡", "生成带防弹飞冗余备件的立创 BOM、非电子清单与嘉立创制板参数卡"),
    ("S6", "机电协同参数化 3D 外壳生成", "读取真实 PCB 板框、孔位与边缘按键直出可打印 OpenSCAD 3D 外壳"),
    ("S7", "零漂移固件引脚与自检程序", "以 PCB PAD_NET 为真值生成可编译 .h 头文件与上电自检骨架代码"),
    ("S8", "分步焊接、万用表排错与总装", "按电源->主控->外设分阶段焊接清单、短路排错决策树与装壳验收"),
)


@dataclass
class WishSpec:
    project_name: str
    prompt: str
    power_mode: str = "dual"  # usb | battery | dual
    wireless: str = "wifi"  # wifi | ble | none
    interactions: list[str] = field(default_factory=lambda: ["button", "led"])
    skill_level: str = "beginner"  # beginner | intermediate | smt
    width_mm: float = 52.0
    height_mm: float = 80.0
    holes: str = "m2"  # m2 | m3 | none
    budget_cny: float = 80.0
    selected_option: str = "balanced"  # economy | balanced | compact
    scaffold_template: str = "esp32_carrier"  # usb_ldo | esp32_carrier
    pending_questions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ArchitectureOption:
    option_id: str
    title: str
    tagline: str
    recommended: bool
    selected: bool
    scaffold_template: str
    board_layers: int
    estimated_bom_cny: list[float]
    hand_solder_difficulty: str
    power_architecture: str
    pros: list[str]
    cons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SelectedPart:
    part_key: str
    category: str
    name: str
    supplier_part: str
    footprint: str
    solder_mode: str
    solder_advice: str
    unit_price_cny: float
    recommended_qty: int
    verified_in_repo: bool
    beginner_note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class JourneyStage:
    stage_id: str
    title: str
    description: str
    status: str  # pending | awaiting_confirmation | completed | skipped
    updated_at: str = ""
    artifacts: list[str] = field(default_factory=list)
    summary: str = ""
    approval_status: str = "not_required"  # not_required | pending_confirmation | approved
    source_sha256: str = ""


@dataclass
class ProjectJourney:
    schema_version: str
    project_name: str
    workspace_dir: str
    created_at: str
    updated_at: str
    stages: list[JourneyStage] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WishResult:
    project_name: str
    out_dir: str
    spec_path: str
    options_md_path: str
    parts_path: str
    journey_path: str
    spec: WishSpec
    options: list[ArchitectureOption]
    selected_parts: list[SelectedPart]
    estimated_total_cny: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_name": self.project_name,
            "out_dir": self.out_dir,
            "spec_path": self.spec_path,
            "options_md_path": self.options_md_path,
            "parts_path": self.parts_path,
            "journey_path": self.journey_path,
            "spec": self.spec.to_dict(),
            "options": [o.to_dict() for o in self.options],
            "selected_parts": [p.to_dict() for p in self.selected_parts],
            "estimated_total_cny": self.estimated_total_cny,
        }


def load_wish_catalog() -> dict[str, Any]:
    try:
        text = pkg_resources.files("lceda_gatepilot.data").joinpath("wish_catalog.json").read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError):
        fallback = Path(__file__).resolve().parent / "data" / "wish_catalog.json"
        text = fallback.read_text(encoding="utf-8")
    return dict(json.loads(text))


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _slugify_project_name(raw: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", raw.strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._")
    return cleaned or "WishHardwareProject"


def ensure_safe_output_dir(out_dir: str | Path) -> Path:
    raw = Path(out_dir)
    for anc in (raw, *raw.parents):
        if anc.is_symlink():
            raise ValueError(f"安全限制：输出目录或其父路径不得为符号链接：{anc}")
    return raw.resolve()


def ensure_writable_artifacts(*paths: Path) -> None:
    for path in paths:
        if path.is_symlink() or (path.is_file() and path.stat().st_nlink > 1):
            raise ValueError(f"产物文件不得为符号链接或硬链接：{path}")
        if path.exists() and not path.is_file():
            raise ValueError(f"产物路径必须为普通文件：{path}")


def find_writable_journey(path: Path, project_dir: Path) -> Path | None:
    if not path.is_file():
        return None
    if path.resolve().is_relative_to(project_dir):
        raise ValueError(f"project_journey.json ({path}) 不得位于原工程目录 ({project_dir}) 内部")
    ensure_writable_artifacts(path)
    return path


def _infer_spec_from_prompt(prompt: str) -> dict[str, Any]:
    low = prompt.lower()
    inferred: dict[str, Any] = {}

    if any(k in low for k in ("锂电", "电池", "充电", "移动", "便携", "battery")):
        if any(k in low for k in ("type-c", "usb", "插电")):
            inferred["power_mode"] = "dual"
        else:
            inferred["power_mode"] = "battery"
    elif any(k in low for k in ("usb", "type-c", "供电", "ldo", "电源板", "常插")):
        inferred["power_mode"] = "usb"

    if any(k in low for k in ("wifi", "wi-fi", "联网", "语音", "闹钟", "天气", "iot", "智能", "esp32")):
        inferred["wireless"] = "wifi"
    elif any(k in low for k in ("蓝牙", "ble", "bluetooth")):
        inferred["wireless"] = "ble"
    elif any(k in low for k in ("纯硬件", "无无线", "离线", "电源", "稳压")):
        inferred["wireless"] = "none"

    interactions: list[str] = []
    if any(k in low for k in ("屏", "oled", "lcd", "显示", "闹钟", "监控")):
        interactions.append("screen")
    if any(k in low for k in ("语音", "麦", "mic", "喇叭", "音频", "说话", "扬声器", "蜂鸣")):
        interactions.append("voice")
    if any(k in low for k in ("按键", "按钮", "开关", "遥控", "button")):
        interactions.append("button")
    if any(k in low for k in ("灯", "led", "ws2812", "rgb", "指示")):
        interactions.append("led")
    if interactions:
        inferred["interactions"] = interactions

    if any(k in low for k in ("smt", "贴片", "代工", "不想焊")):
        inferred["skill_level"] = "smt"
    elif any(k in low for k in ("老手", "熟练", "进阶")):
        inferred["skill_level"] = "intermediate"
    elif any(k in low for k in ("小白", "新手", "手焊", "烙铁", "零基础")):
        inferred["skill_level"] = "beginner"

    m_size = re.search(r"(\d{2,3}(?:\.\d+)?)\s*[xX×*]\s*(\d{2,3}(?:\.\d+)?)\s*(?:mm)?", prompt)
    if m_size:
        inferred["width_mm"] = float(m_size.group(1))
        inferred["height_mm"] = float(m_size.group(2))

    if "m3" in low:
        inferred["holes"] = "m3"
    elif any(k in low for k in ("m2", "安装孔", "螺丝孔", "固定孔", "外壳")):
        inferred["holes"] = "m2"
    elif any(k in low for k in ("无孔", "不打孔")):
        inferred["holes"] = "none"

    m_budget = re.search(r"(-?\d+(?:\.\d+)?)\s*(?:元|块|cny|rmb)", low)
    if m_budget:
        inferred["budget_cny"] = float(m_budget.group(1))

    return inferred


def _build_pending_questions(prompt: str, inferred: dict[str, Any], overrides: dict[str, Any]) -> list[str]:
    merged = {**inferred, **overrides}
    questions: list[str] = []
    if "power_mode" not in merged:
        questions.append("供电方式：打算一直插 USB/Type-C 使用，还是需要内置锂电池脱线使用？")
    if "wireless" not in merged:
        questions.append("联网能力：是否需要 Wi-Fi/蓝牙远程联网或语音控制，还是纯本地工作即可？")
    if "interactions" not in merged:
        questions.append("交互方式：需要屏幕显示、按键控制、声音播报还是仅需指示灯？")
    if "skill_level" not in merged:
        questions.append("动手方式：只有普通电烙铁纯手焊，还是愿意小阻容直接走嘉立创基础库 SMT 贴片？")
    if "width_mm" not in merged:
        questions.append("尺寸与装壳：目标放在桌面/手里希望做多大（默认推荐约 52x80mm 卡片大小并带 M2 外壳孔）？")
    return questions


def update_journey_stage(
    journey_path: str | Path,
    stage_id: str,
    status: str,
    artifacts: list[str] | None = None,
    summary: str = "",
    approval_status: str | None = None,
    source_sha256: str = "",
) -> ProjectJourney | None:
    """Safely update one stage inside an existing `project_journey.json` file."""
    jp = Path(journey_path)
    if not jp.is_file():
        return None
    ensure_writable_artifacts(jp)
    raw = json.loads(jp.read_text(encoding="utf-8"))
    now = _now_iso()
    stages = []
    for st in raw.get("stages") or []:
        if st.get("stage_id") == stage_id:
            st["status"] = status
            st["updated_at"] = now
            if artifacts is not None:
                existing = list(st.get("artifacts") or [])
                for art in artifacts:
                    if art not in existing:
                        existing.append(art)
                st["artifacts"] = existing
            if summary:
                st["summary"] = summary
            if approval_status is not None:
                st["approval_status"] = approval_status
            if source_sha256:
                st["source_sha256"] = source_sha256
        stages.append(JourneyStage(**st))
    journey = ProjectJourney(
        schema_version=str(raw.get("schema_version") or "1.0"),
        project_name=str(raw.get("project_name") or ""),
        workspace_dir=str(raw.get("workspace_dir") or jp.parent.as_posix()),
        created_at=str(raw.get("created_at") or now),
        updated_at=now,
        stages=stages,
    )
    jp.write_text(json.dumps(journey.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return journey


ALLOWED_GATE_STAGES = ("S1", "S4", "S5", "S8")


def _resolve_journey_project_dir(raw: dict[str, Any], stages: list[JourneyStage]) -> Path | None:
    by_id = {js.stage_id: js for js in stages}
    s3 = by_id.get("S3")
    candidates: list[Path] = []
    if s3 and s3.artifacts:
        for art in s3.artifacts:
            p = Path(art)
            if p.is_dir():
                candidates.append(p)
            elif p.is_file():
                candidates.append(p.parent)
    ws = raw.get("workspace_dir")
    if ws:
        candidates.append(Path(str(ws)) / "stage_s3" / "project")
    for cand in candidates:
        if cand.is_dir() and any(cand.glob("*.eprj3")):
            return cand
    for cand in candidates:
        if cand.is_dir() and (cand / "project.json").is_file():
            return cand
    return None


def confirm_journey_stage(
    journey_path: str | Path,
    stage_id: str,
    note: str = "",
    project_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Explicitly record human approval for a journey gate stage (`S1`/`S4`/`S5`/`S8`) with prerequisite & SHA checks."""
    if stage_id not in ALLOWED_GATE_STAGES:
        raise ValueError(f"仅支持确认人机闸门阶段 {ALLOWED_GATE_STAGES}，不支持：{stage_id}")
    jp = Path(journey_path)
    if not jp.is_file():
        raise FileNotFoundError(f"project_journey.json 不存在：{jp}")
    ensure_writable_artifacts(jp)
    raw = json.loads(jp.read_text(encoding="utf-8"))
    now = _now_iso()
    stages: list[JourneyStage] = [JourneyStage(**st) for st in (raw.get("stages") or [])]
    by_id = {js.stage_id: js for js in stages}
    target_stage = by_id.get(stage_id)
    if target_stage is None:
        raise ValueError(f"未找到阶段 ID：{stage_id}")

    def _persist_journey() -> None:
        journey = ProjectJourney(
            schema_version=str(raw.get("schema_version") or "1.0"),
            project_name=str(raw.get("project_name") or ""),
            workspace_dir=str(raw.get("workspace_dir") or jp.parent.as_posix()),
            created_at=str(raw.get("created_at") or now),
            updated_at=now,
            stages=stages,
        )
        jp.write_text(json.dumps(journey.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    def _req(sid: str, *, need_completed: bool = False, need_approved: bool = False) -> None:
        s = by_id.get(sid)
        if s is None:
            raise ValueError(f"前置阶段 {sid} 缺失")
        if need_completed and s.status != "completed":
            raise ValueError(f"必须先完成前置阶段 {sid} (当前 status={s.status}) 后才能确认 {stage_id}")
        if need_approved and s.approval_status != "approved":
            raise ValueError(f"必须先经人工确认前置闸门 {sid} (当前 approval_status={s.approval_status}) 后才能确认 {stage_id}")

    if stage_id == "S1":
        _req("S0", need_completed=True)
        _req("S1", need_completed=True)
    elif stage_id == "S4":
        _req("S1", need_approved=True)
        _req("S3", need_completed=True)
    elif stage_id == "S5":
        _req("S4", need_completed=True, need_approved=True)
        _req("S5", need_completed=True)
    elif stage_id == "S8":
        _req("S4", need_completed=True, need_approved=True)
        _req("S5", need_completed=True, need_approved=True)
        _req("S7", need_completed=True)
        _req("S8", need_completed=True)

    eff_project_dir = Path(project_dir) if project_dir is not None else _resolve_journey_project_dir(raw, stages)
    if stage_id in ("S4", "S5", "S8") and (eff_project_dir is None or not eff_project_dir.is_dir()):
        raise ValueError(f"确认 {stage_id} 阶段必须提供有效工程目录 (--project) 以校验工程指纹 source_sha256")

    curr_sha = ""
    if eff_project_dir is not None:
        from .eprj3_parser import parse_eprj3_project

        curr_sha = parse_eprj3_project(eff_project_dir).project_tree_sha256
        if stage_id in ("S4", "S5", "S8") and not curr_sha:
            raise ValueError(f"无法计算 {eff_project_dir} 的工程指纹 source_sha256")

        if stage_id == "S4" and target_stage.source_sha256 and target_stage.source_sha256 != curr_sha:
            for dep_id in ("S5", "S6", "S7", "S8"):
                dep = by_id.get(dep_id)
                if dep is None:
                    continue
                if dep.status != "completed" and dep.approval_status != "approved":
                    continue
                if dep.approval_status == "approved":
                    dep.approval_status = "pending_confirmation"
                if dep.status == "completed":
                    dep.status = "awaiting_confirmation"
                dep.updated_at = now
                dep.summary = f"上游 S4 已随新工程指纹重新签核，需基于新版工程重跑 {dep_id}"

        s4 = by_id.get("S4")
        if stage_id in ("S5", "S8") and (not s4 or not s4.source_sha256 or s4.source_sha256 != curr_sha):
            if s4 is not None:
                s4.approval_status = "pending_confirmation"
                s4.status = "awaiting_confirmation"
                s4.updated_at = now
                s4.summary = "工程文件自 S4 确认后发生变更或缺少指纹绑定，已失效，需重新确认 S4"
                _persist_journey()
            s4_sha_hint = s4.source_sha256[:12] if (s4 and s4.source_sha256) else "MISSING"
            raise ValueError(
                f"当前工程指纹 ({curr_sha[:12]}) 与 S4 已确认指纹 ({s4_sha_hint}) 不一致；请先重新通过 S4 门禁确认"
            )

        if stage_id in ("S5", "S8") and (not target_stage.source_sha256 or target_stage.source_sha256 != curr_sha):
            target_stage.approval_status = "pending_confirmation"
            target_stage.status = "awaiting_confirmation"
            target_stage.updated_at = now
            _persist_journey()
            tgt_sha_hint = target_stage.source_sha256[:12] if target_stage.source_sha256 else "MISSING"
            raise ValueError(
                f"当前工程指纹 ({curr_sha[:12]}) 与 {stage_id} 产物指纹 ({tgt_sha_hint}) 不一致或缺失绑定；请重跑该阶段"
            )

        if stage_id == "S8":
            s5 = by_id.get("S5")
            if not s5 or not s5.source_sha256 or s5.source_sha256 != curr_sha:
                if s5 is not None:
                    s5.approval_status = "pending_confirmation"
                    s5.status = "awaiting_confirmation"
                    s5.updated_at = now
                    s5.summary = "工程指纹与 S5 已确认指纹不一致或缺失绑定，需重新确认 S5"
                    _persist_journey()
                s5_sha_hint = s5.source_sha256[:12] if (s5 and s5.source_sha256) else "MISSING"
                raise ValueError(
                    f"当前工程指纹 ({curr_sha[:12]}) 与 S5 已确认指纹 ({s5_sha_hint}) 不一致；请重跑并确认 S5"
                )
            s7 = by_id.get("S7")
            if s7 is not None and (not s7.source_sha256 or s7.source_sha256 != curr_sha):
                s7.status = "awaiting_confirmation"
                s7.updated_at = now
                s7.summary = "工程指纹与 S7 固件交接产物不一致或缺失绑定，需重新生成 handoff"
                _persist_journey()
                s7_sha_hint = s7.source_sha256[:12] if s7.source_sha256 else "MISSING"
                raise ValueError(
                    f"当前工程指纹 ({curr_sha[:12]}) 与 S7 产物指纹 ({s7_sha_hint}) 不一致；请重跑 S7 handoff"
                )

    target_stage.approval_status = "approved"
    if target_stage.status in ("pending", "awaiting_confirmation"):
        target_stage.status = "completed"
    if curr_sha:
        target_stage.source_sha256 = curr_sha
    target_stage.updated_at = now
    if note.strip():
        target_stage.summary = (
            f"{target_stage.summary}；用户确认：{note.strip()}"
            if target_stage.summary
            else f"用户确认：{note.strip()}"
        )

    _persist_journey()
    return asdict(target_stage)


def run_wish(
    prompt: str,
    out_dir: str | Path,
    *,
    name: str | None = None,
    power_mode: str | None = None,
    wireless: str | None = None,
    interactions: list[str] | str | None = None,
    skill_level: str | None = None,
    width_mm: float | None = None,
    height_mm: float | None = None,
    holes: str | None = None,
    budget_cny: float | None = None,
    selected_option: str | None = None,
    spec_json: str | Path | None = None,
    force_overwrite: bool = False,
) -> WishResult:
    """Execute S0-S2 wish clarification, layperson option comparison, and part pre-selection."""
    if not prompt.strip() and not spec_json:
        raise ValueError("请至少提供一句自然语言硬件许愿描述 (--prompt) 或 --spec-json")

    dst = ensure_safe_output_dir(out_dir)
    if dst.exists() and any(dst.iterdir()) and not (dst / GATEPILOT_MARKER).is_file() and not force_overwrite:
        raise ValueError(f"目标输出目录 {dst} 非空且非 GatePilot 产物目录，请换新目录或启用 --force-overwrite")

    catalog = load_wish_catalog()
    inferred = _infer_spec_from_prompt(prompt)

    file_spec: dict[str, Any] = {}
    if spec_json:
        raw_file = json.loads(Path(spec_json).read_text(encoding="utf-8"))
        if not isinstance(raw_file, dict):
            raise ValueError("--spec-json 顶层必须为 JSON 对象")
        file_spec = raw_file

    overrides: dict[str, Any] = {}
    if power_mode is not None:
        overrides["power_mode"] = power_mode
    if wireless is not None:
        overrides["wireless"] = wireless
    if interactions is not None:
        if isinstance(interactions, str):
            overrides["interactions"] = [x.strip().lower() for x in interactions.split(",") if x.strip()]
        else:
            overrides["interactions"] = [str(x).strip().lower() for x in interactions if str(x).strip()]
    if skill_level is not None:
        overrides["skill_level"] = skill_level
    if width_mm is not None:
        overrides["width_mm"] = float(width_mm)
    if height_mm is not None:
        overrides["height_mm"] = float(height_mm)
    if holes is not None:
        overrides["holes"] = holes
    if budget_cny is not None:
        overrides["budget_cny"] = float(budget_cny)
    if selected_option is not None:
        overrides["selected_option"] = selected_option

    merged = {**inferred, **file_spec, **overrides}

    eff_power = str(merged.get("power_mode") or ("dual" if merged.get("wireless", "wifi") != "none" else "usb")).lower()
    if eff_power not in ALLOWED_POWER_MODES:
        raise ValueError(f"不支持的 power_mode={eff_power}，可选：{ALLOWED_POWER_MODES}")

    eff_wireless = str(merged.get("wireless") or "wifi").lower()
    if eff_wireless not in ALLOWED_WIRELESS_MODES:
        raise ValueError(f"不支持的 wireless={eff_wireless}，可选：{ALLOWED_WIRELESS_MODES}")

    eff_skill = str(merged.get("skill_level") or "beginner").lower()
    if eff_skill not in ALLOWED_SKILL_LEVELS:
        raise ValueError(f"不支持的 skill_level={eff_skill}，可选：{ALLOWED_SKILL_LEVELS}")

    eff_holes = str(merged.get("holes") or "m2").lower()
    if eff_holes not in ALLOWED_HOLE_TYPES:
        raise ValueError(f"不支持的 holes={eff_holes}，可选：{ALLOWED_HOLE_TYPES}")

    eff_interactions = list(merged.get("interactions") or ["button", "led"])
    default_width = 48.0 if eff_wireless == "none" and not {"screen", "voice"} & set(eff_interactions) else 52.0
    eff_budget = float(merged.get("budget_cny", 80.0))
    eff_width = float(merged.get("width_mm", default_width))
    eff_height = float(merged.get("height_mm", 78.0))
    if not all(math.isfinite(value) and value > 0 for value in (eff_budget, eff_width, eff_height)):
        raise ValueError("板框尺寸和预算必须为有限正数")

    # 推荐方案启发式
    if eff_skill == "smt" or (eff_width <= 45 and eff_height <= 65 and eff_budget >= 75):
        recommended_opt = "compact"
    elif eff_wireless == "none" and not ({"screen", "voice"} & set(eff_interactions)) and eff_budget <= 60:
        recommended_opt = "economy"
    else:
        recommended_opt = "balanced"

    eff_selected = str(merged.get("selected_option") or recommended_opt).lower()
    if eff_selected not in ALLOWED_OPTIONS:
        raise ValueError(f"不支持的 selected_option={eff_selected}，可选：{ALLOWED_OPTIONS}")

    raw_name = name or str(file_spec.get("project_name") or "").strip() or "WishHardware_Demo"
    proj_name = _slugify_project_name(raw_name)

    options_list: list[ArchitectureOption] = []
    tpl_map = {t["id"]: t for t in catalog.get("architecture_templates", [])}
    for opt_id in ALLOWED_OPTIONS:
        t = tpl_map[opt_id]
        options_list.append(
            ArchitectureOption(
                option_id=opt_id,
                title=str(t["title"]),
                tagline=str(t["tagline"]),
                recommended=(opt_id == recommended_opt),
                selected=(opt_id == eff_selected),
                scaffold_template=str(t["scaffold_template"]),
                board_layers=int(t["board_layers"]),
                estimated_bom_cny=[float(x) for x in t["estimated_bom_cny"]],
                hand_solder_difficulty=str(t["hand_solder_difficulty"]),
                power_architecture=str(t["power_architecture"]),
                pros=list(t["pros"]),
                cons=list(t["cons"]),
            )
        )

    selected_tpl = tpl_map[eff_selected]
    if selected_option is not None and eff_selected != file_spec.get("selected_option"):
        scaffold_tpl = str(selected_tpl["scaffold_template"])
    else:
        scaffold_tpl = str(file_spec.get("scaffold_template") or selected_tpl["scaffold_template"])
    if scaffold_tpl not in ("usb_ldo", "esp32_carrier"):
        raise ValueError(f"不支持的 scaffold_template={scaffold_tpl}")

    pending_questions = _build_pending_questions(prompt, inferred, {**file_spec, **overrides})

    spec = WishSpec(
        project_name=proj_name,
        prompt=prompt.strip() or str(file_spec.get("prompt") or ""),
        power_mode=eff_power,
        wireless=eff_wireless,
        interactions=eff_interactions,
        skill_level=eff_skill,
        width_mm=round(eff_width, 2),
        height_mm=round(eff_height, 2),
        holes=eff_holes,
        budget_cny=round(eff_budget, 2),
        selected_option=eff_selected,
        scaffold_template=scaffold_tpl,
        pending_questions=pending_questions,
    )

    # 构建 S2 选型清单
    parts_catalog: dict[str, Any] = catalog.get("parts", {})
    part_keys: list[str] = list(selected_tpl.get("default_parts") or [])
    if "voice" in eff_interactions and "AUDIO_MIC_AMP_PACK" not in part_keys:
        part_keys.append("AUDIO_MIC_AMP_PACK")
    if "screen" in eff_interactions and "DISPLAY_LCD_HDR" not in part_keys:
        part_keys.append("DISPLAY_LCD_HDR")
    if eff_power in ("battery", "dual") and "CONN_BAT_2P" not in part_keys:
        part_keys.append("CONN_BAT_2P")

    selected_parts: list[SelectedPart] = []
    est_total = 0.0
    for pk in part_keys:
        pinfo = parts_catalog.get(pk)
        if not pinfo:
            continue
        mode = str(pinfo.get("solder_mode") or "MODERATE_HAND")
        if mode == "EASY_HAND":
            advice = "新手可直接使用普通电烙铁轻松手焊"
        elif mode == "RECOMMEND_SMT":
            advice = "强烈建议勾选嘉立创 SMT 贴装，或改用排针外接模块"
        else:
            advice = "普通尖头烙铁+助焊剂可焊；若无经验可交给嘉立创基础库 SMT"

        is_passive_pack = "PASSIVE" in pk
        qty = 2 if is_passive_pack else 1
        unit_price = float(pinfo.get("unit_price_cny") or 0.0)
        est_total += unit_price * qty
        selected_parts.append(
            SelectedPart(
                part_key=pk,
                category=str(pinfo.get("category") or "其他"),
                name=str(pinfo.get("name") or pk),
                supplier_part=str(pinfo.get("supplier_part") or "TBD"),
                footprint=str(pinfo.get("footprint") or "-"),
                solder_mode=mode,
                solder_advice=advice,
                unit_price_cny=unit_price,
                recommended_qty=qty,
                verified_in_repo=bool(pinfo.get("verified_in_repo", False)),
                beginner_note=str(pinfo.get("beginner_note") or ""),
            )
        )

    marker_file = dst / GATEPILOT_MARKER
    spec_file = dst / "design_spec.json"
    options_file = dst / "architecture_options.md"
    parts_file = dst / "selected_parts.json"
    journey_file = dst / "project_journey.json"
    ensure_writable_artifacts(marker_file, spec_file, options_file, parts_file, journey_file)
    dst.mkdir(parents=True, exist_ok=True)
    marker_file.write_text("LCEDA-GatePilot workspace\n", encoding="utf-8")

    spec_file.write_text(json.dumps(spec.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    parts_file.write_text(
        json.dumps(
            {
                "selected_option": eff_selected,
                "estimated_parts_subtotal_cny": round(est_total, 2),
                "parts": [p.to_dict() for p in selected_parts],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # 渲染面向非专业人士的白话方案对比 Markdown
    user_explicit_select = selected_option is not None
    selection_line = (
        f"- **当前已拍板方案**：`{eff_selected}`（起步工程模板：`{scaffold_tpl}`）"
        if user_explicit_select
        else f"- **系统预填推荐方案（待用户拍板）**：`{eff_selected}`（起步工程模板：`{scaffold_tpl}`；未确认前 S1 处于 `pending_confirmation`）"
    )
    md_lines: list[str] = [
        f"# {proj_name} — 硬件方案白话对比与选型拍板卡（S0–S2）",
        "",
        f"- **原始许愿**：{spec.prompt}",
        f"- **工程指标锁定**：供电=`{spec.power_mode}` | 无线=`{spec.wireless}` | 交互=`{', '.join(spec.interactions)}` | 焊接技能=`{spec.skill_level}` | 目标尺寸=`{spec.width_mm} x {spec.height_mm} mm` | 外壳固定孔=`{spec.holes.upper()}`",
        selection_line,
        "",
    ]
    if pending_questions:
        md_lines.append("## 建议向用户核对的 5 项决策问题（确认或补充参数后方可拍板进入 S3 建工程）")
        for idx, q in enumerate(pending_questions, 1):
            md_lines.append(f"{idx}. {q}")
        md_lines.append("")

    md_lines.extend(
        [
            "## 三套方案一目了然对比",
            "",
            "| 方案 | 适合谁 | 层数 | 预估成本 | 手焊难度 | 核心特点 | 状态 |",
            "| :--- | :--- | :---: | :---: | :--- | :--- | :---: |",
        ]
    )
    for opt in options_list:
        if user_explicit_select:
            mark = "**✅ 用户已拍板**" if opt.selected else ("⭐ 系统推荐" if opt.recommended else "-")
        else:
            mark = "⭐ 推荐（待用户拍板）" if opt.selected or opt.recommended else "-"
        cost_str = f"¥{int(opt.estimated_bom_cny[0])}–¥{int(opt.estimated_bom_cny[1])}"
        md_lines.append(
            f"| `{opt.option_id}` {opt.title} | {tpl_map[opt.option_id]['target_audience']} | {opt.board_layers} 层 | {cost_str} | {opt.hand_solder_difficulty} | {opt.tagline} | {mark} |"
        )
    md_lines.append("")

    for opt in options_list:
        if user_explicit_select and opt.selected:
            badge = "（用户已拍板）"
        elif opt.selected or opt.recommended:
            badge = "（系统推荐-待确认）" if not user_explicit_select else "（系统推荐）"
        else:
            badge = ""
        md_lines.extend(
            [
                f"### {opt.title} {badge}",
                f"- **一句话概括**：{opt.tagline}",
                f"- **供电架构**：{opt.power_architecture}",
                "- **优点**：",
                *[f"  - {p}" for p in opt.pros],
                "- **短板与风险提示**：",
                *[f"  - ⚠️ {c}" for c in opt.cons],
                "",
            ]
        )

    s2_header = (
        "## S2 预选关键器件与立创可采购预检（已按选定方案过滤）"
        if user_explicit_select
        else "## S2 预选关键器件与立创可采购预检（按系统预填推荐方案预估，待用户拍板）"
    )
    md_lines.extend(
        [
            s2_header,
            "",
            "| 类别 | 器件名称 | 立创编号 | 焊接友好度 | 建议分工 | 避坑说明 |",
            "| :--- | :--- | :---: | :---: | :--- | :--- |",
        ]
    )
    for sp in selected_parts:
        md_lines.append(
            f"| {sp.category} | {sp.name} | `{sp.supplier_part}` | `{sp.solder_mode}` | {sp.solder_advice} | {sp.beginner_note} |"
        )
    md_lines.extend(
        [
            "",
            f"- **下一步命令（S3 生成可打开的 `.eprj3` 嘉立创起步工程）**：",
            f"  `gatepilot scaffold --spec {spec_file.as_posix()} --out-dir {(dst / 'stage_s3').as_posix()}`",
            "",
        ]
    )
    options_file.write_text("\n".join(md_lines), encoding="utf-8")

    now = _now_iso()
    stages: list[JourneyStage] = []
    for sid, title, desc in STAGES_DEFINITION:
        if sid in ("S0", "S1", "S2"):
            st_status = "completed"
            arts = [
                spec_file.as_posix() if sid == "S0" else (options_file.as_posix() if sid == "S1" else parts_file.as_posix())
            ]
            sm = (
                f"已生成（选定方案 `{eff_selected}`，预估核心器件参考费用 ¥{est_total:.1f}）"
                if sid == "S2" and user_explicit_select
                else (
                    f"已生成（系统预填方案 `{eff_selected}`，待用户确认；预估核心器件参考费用 ¥{est_total:.1f}）"
                    if sid == "S2"
                    else "已完成需求规格与方案对比输出"
                )
            )
            if sid == "S1":
                ap_status = "approved" if selected_option is not None else "pending_confirmation"
            else:
                ap_status = "not_required"
        else:
            st_status = "pending"
            arts = []
            sm = ""
            ap_status = "not_required"
        stages.append(
            JourneyStage(
                stage_id=sid,
                title=title,
                description=desc,
                status=st_status,
                updated_at=now if st_status == "completed" else "",
                artifacts=arts,
                summary=sm,
                approval_status=ap_status,
            )
        )

    journey = ProjectJourney(
        schema_version="1.0",
        project_name=proj_name,
        workspace_dir=dst.as_posix(),
        created_at=now,
        updated_at=now,
        stages=stages,
    )
    journey_file.write_text(json.dumps(journey.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    return WishResult(
        project_name=proj_name,
        out_dir=dst.as_posix(),
        spec_path=spec_file.as_posix(),
        options_md_path=options_file.as_posix(),
        parts_path=parts_file.as_posix(),
        journey_path=journey_file.as_posix(),
        spec=spec,
        options=options_list,
        selected_parts=selected_parts,
        estimated_total_cny=round(est_total, 2),
    )
