"""Shared JLCPCB / LCSC manufacturing & free-prototype policy constants."""

from __future__ import annotations

from typing import Any

JLC_POLICY_SNAPSHOT = "JLC-CN-2026-12"
JLC_POLICY_SOURCES = (
    "https://www.jlc.com/coupons",
    "https://www.jlc.com/portal/server_guide_37595.html",
    "https://www.jlc.com/portal/server_guide_37576.html",
)

JLC_FREE_MIN_SIDE_MM = 10.0
JLC_FREE_MAX_SIDE_MM = 100.0


def evaluate_jlc_free_envelope(
    width_mm: float | None,
    height_mm: float | None,
    copper_layers: int,
    *,
    has_internal_cutouts: bool = False,
    has_closed_outline: bool = True,
) -> dict[str, Any]:
    """Evaluate geometric & layer compatibility against JLCPCB free-prototype rules."""
    if width_mm is None or height_mm is None:
        return {
            "policy_snapshot": JLC_POLICY_SNAPSHOT,
            "fact_grade": "UNVERIFIED",
            "eligible_geometry": False,
            "manual_review_required": True,
            "reason": "缺少有效板框尺寸，无法判定免费打样券边界。",
            "disqualifiers": ["缺少有效板框"],
            "process_checklist": [],
        }

    size_ok = (JLC_FREE_MIN_SIDE_MM <= width_mm <= JLC_FREE_MAX_SIDE_MM) and (
        JLC_FREE_MIN_SIDE_MM <= height_mm <= JLC_FREE_MAX_SIDE_MM
    )
    layer_ok = 1 <= copper_layers <= 4
    disqualifiers: list[str] = []
    if not size_ok:
        disqualifiers.append(
            f"尺寸 {width_mm:.2f}x{height_mm:.2f} mm 超出常见免费券 {JLC_FREE_MIN_SIDE_MM:.0f}–{JLC_FREE_MAX_SIDE_MM:.0f} mm 范围"
        )
    if not layer_ok:
        if copper_layers == 6:
            disqualifiers.append("6 层板不可使用 1–4 层通用免费券（需单独核对当期 6 层专属券规则）")
        else:
            disqualifiers.append(f"铜层数 {copper_layers} 层不在 1–4 层常规免费券范围内")
    if not has_closed_outline:
        disqualifiers.append("板框路径存在未闭合缺陷，审单将被退回")
    if has_internal_cutouts:
        disqualifiers.append("检测到多轮廓/内铣槽，可能触发额外锣槽/拼板判定，须下单页人工核验")

    return {
        "policy_snapshot": JLC_POLICY_SNAPSHOT,
        "policy_sources": list(JLC_POLICY_SOURCES),
        "fact_grade": "ESTIMATE",
        "eligible_geometry": size_ok and layer_ok and has_closed_outline,
        "manual_review_required": bool(has_internal_cutouts or not layer_ok or not has_closed_outline or not size_ok),
        "width_mm": round(width_mm, 4),
        "height_mm": round(height_mm, 4),
        "copper_layers": copper_layers,
        "within_100x100_and_ge_10mm": size_ok,
        "within_1_to_4_layers": layer_ok,
        "disqualifiers": disqualifiers,
        "process_checklist": [
            "单片矩形出货（严禁拼板、工艺边或 V 割）",
            "1/4 层常规免费券通常仅限绿油白字、1.6 mm 板厚、不支持阻抗控制（2 层通用券部分活动支持杂油；6 层需以当期领券页面为准）",
            "打样前严禁公开发布至开源平台（开源/返单/拆单通常不支持免费券）",
            "EDA 专用券要求 100% 嘉立创 EDA 绘制；通用券通常需上月实付门槛并走嘉立创下单助手/移动端",
            f"上述政策口径快照日期 {JLC_POLICY_SNAPSHOT}，属 ESTIMATE 参考，实际资格以当前下单页为准，严禁自动下单付款",
        ],
    }
