"""Deterministic 2D computational geometry primitives (mm) for DFM gates."""

from __future__ import annotations

import math
from typing import Sequence

Point = tuple[float, float]


def point_on_segment(pt: Point, a: Point, b: Point, eps: float = 1e-9) -> bool:
    return dist_point_to_segment(pt, a, b) <= eps


def point_in_polygon(pt: Point, poly: Sequence[Point], boundary_inclusive: bool = True) -> bool:
    """Ray-casting point-in-polygon check with deterministic boundary handling."""
    n = len(poly)
    if n < 3:
        return False
    if boundary_inclusive:
        for i in range(n):
            if point_on_segment(pt, poly[i], poly[(i + 1) % n]):
                return True
    x, y = pt
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-18) + xi):
            inside = not inside
        j = i
    return inside


def _dot(ax: float, ay: float, bx: float, by: float) -> float:
    return ax * bx + ay * by


def _cross(ax: float, ay: float, bx: float, by: float) -> float:
    return ax * by - ay * bx


def dist_point_to_segment(pt: Point, a: Point, b: Point) -> float:
    px, py = pt
    ax, ay = a
    bx, by = b
    vx, vy = bx - ax, by - ay
    seg_len2 = vx * vx + vy * vy
    if seg_len2 <= 1e-18:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / seg_len2))
    proj_x = ax + t * vx
    proj_y = ay + t * vy
    return math.hypot(px - proj_x, py - proj_y)


def segments_intersect(a1: Point, a2: Point, b1: Point, b2: Point) -> bool:
    def _orient(p: Point, q: Point, r: Point) -> float:
        return _cross(q[0] - p[0], q[1] - p[1], r[0] - p[0], r[1] - p[1])

    def _on_seg(p: Point, q: Point, r: Point) -> bool:
        return (
            min(p[0], r[0]) - 1e-12 <= q[0] <= max(p[0], r[0]) + 1e-12
            and min(p[1], r[1]) - 1e-12 <= q[1] <= max(p[1], r[1]) + 1e-12
        )

    o1 = _orient(a1, a2, b1)
    o2 = _orient(a1, a2, b2)
    o3 = _orient(b1, b2, a1)
    o4 = _orient(b1, b2, a2)

    if ((o1 > 1e-12 and o2 < -1e-12) or (o1 < -1e-12 and o2 > 1e-12)) and (
        (o3 > 1e-12 and o4 < -1e-12) or (o3 < -1e-12 and o4 > 1e-12)
    ):
        return True
    if abs(o1) <= 1e-12 and _on_seg(a1, b1, a2):
        return True
    if abs(o2) <= 1e-12 and _on_seg(a1, b2, a2):
        return True
    if abs(o3) <= 1e-12 and _on_seg(b1, a1, b2):
        return True
    if abs(o4) <= 1e-12 and _on_seg(b1, a2, b2):
        return True
    return False


def dist_segment_to_segment(a1: Point, a2: Point, b1: Point, b2: Point) -> float:
    if segments_intersect(a1, a2, b1, b2):
        return 0.0
    return min(
        dist_point_to_segment(a1, b1, b2),
        dist_point_to_segment(a2, b1, b2),
        dist_point_to_segment(b1, a1, a2),
        dist_point_to_segment(b2, a1, a2),
    )


def dist_point_to_polygon(pt: Point, poly: Sequence[Point]) -> float:
    """Distance from point to filled polygon (0.0 if inside/on boundary)."""
    if not poly:
        return float("inf")
    if len(poly) == 1:
        return math.hypot(pt[0] - poly[0][0], pt[1] - poly[0][1])
    if len(poly) == 2:
        return dist_point_to_segment(pt, poly[0], poly[1])
    if point_in_polygon(pt, poly):
        return 0.0
    n = len(poly)
    return min(dist_point_to_segment(pt, poly[i], poly[(i + 1) % n]) for i in range(n))


def dist_segment_to_polygon(a: Point, b: Point, poly: Sequence[Point]) -> float:
    """Distance from segment [a, b] to filled polygon (0.0 if intersecting/inside)."""
    if not poly:
        return float("inf")
    if len(poly) == 1:
        return dist_point_to_segment(poly[0], a, b)
    if len(poly) == 2:
        return dist_segment_to_segment(a, b, poly[0], poly[1])
    if point_in_polygon(a, poly) or point_in_polygon(b, poly):
        return 0.0
    n = len(poly)
    d_min = float("inf")
    for i in range(n):
        c, d = poly[i], poly[(i + 1) % n]
        if segments_intersect(a, b, c, d):
            return 0.0
        d_seg = dist_segment_to_segment(a, b, c, d)
        if d_seg < d_min:
            d_min = d_seg
    return d_min


def dist_polygon_to_polygon(poly1: Sequence[Point], poly2: Sequence[Point]) -> float:
    """Distance between two filled polygons (0.0 if overlapping or nested)."""
    if not poly1 or not poly2:
        return float("inf")
    if len(poly1) == 2:
        return dist_segment_to_polygon(poly1[0], poly1[1], poly2)
    if len(poly2) == 2:
        return dist_segment_to_polygon(poly2[0], poly2[1], poly1)
    if any(point_in_polygon(p, poly2) for p in poly1) or any(point_in_polygon(p, poly1) for p in poly2):
        return 0.0
    n1 = len(poly1)
    n2 = len(poly2)
    d_min = float("inf")
    for i in range(n1):
        a1, a2 = poly1[i], poly1[(i + 1) % n1]
        for j in range(n2):
            b1, b2 = poly2[j], poly2[(j + 1) % n2]
            if segments_intersect(a1, a2, b1, b2):
                return 0.0
            d = dist_segment_to_segment(a1, a2, b1, b2)
            if d < d_min:
                d_min = d
    return d_min


def dist_point_to_pour(pt: Point, outer: Sequence[Point], holes: Sequence[Sequence[Point]]) -> float:
    """Distance from point to copper island with holes (0.0 only if inside outer and outside all holes)."""
    if not outer or len(outer) < 3:
        return float("inf")
    if not point_in_polygon(pt, outer):
        return dist_point_to_polygon(pt, outer)
    for h in holes:
        if len(h) >= 3 and point_in_polygon(pt, h, boundary_inclusive=False):
            # 点位于内洞之中：到实铜的距离即到该内洞壁的最短距离
            return min(dist_point_to_segment(pt, h[i], h[(i + 1) % len(h)]) for i in range(len(h)))
    return 0.0


def dist_polygon_to_pour(poly: Sequence[Point], outer: Sequence[Point], holes: Sequence[Sequence[Point]]) -> float:
    """Distance from a filled polygon to a copper island with holes."""
    if not outer or not poly or len(outer) < 3:
        return float("inf")
    if dist_polygon_to_polygon(poly, outer) > 0.0:
        return dist_polygon_to_polygon(poly, outer)
    # 若 poly 完整严格落入某个内洞之中（顶点都在洞内且与洞壁无碰撞），则返回到洞壁的最短距离
    for h in holes:
        if len(h) >= 3 and all(point_in_polygon(p, h, boundary_inclusive=False) for p in poly):
            # 再确保 poly 边不跨出洞边界
            crosses = False
            n_p = len(poly)
            n_h = len(h)
            for i in range(n_p):
                for j in range(n_h):
                    if segments_intersect(poly[i], poly[(i + 1) % n_p], h[j], h[(j + 1) % n_h]):
                        crosses = True
                        break
                if crosses:
                    break
            if not crosses:
                d_min = float("inf")
                for i in range(n_p):
                    for j in range(n_h):
                        d_min = min(d_min, dist_segment_to_segment(poly[i], poly[(i + 1) % n_p], h[j], h[(j + 1) % n_h]))
                return d_min
    return 0.0


def oriented_rect_polygon(cx: float, cy: float, width: float, height: float, angle_deg: float) -> list[Point]:
    hw = width / 2.0
    hh = height / 2.0
    rad = math.radians(angle_deg)
    ca = math.cos(rad)
    sa = math.sin(rad)
    corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    return [(cx + dx * ca - dy * sa, cy + dx * sa + dy * ca) for dx, dy in corners]


def sample_ellipse_polygon(cx: float, cy: float, width: float, height: float, angle_deg: float, steps: int = 16) -> list[Point]:
    # 使用外接多边形 (1 / cos(pi/steps)) 保证圆形/椭圆检查偏向保守不低估轮廓
    scale = 1.0 / math.cos(math.pi / steps)
    rx = (width / 2.0) * scale
    ry = (height / 2.0) * scale
    rad = math.radians(angle_deg)
    ca = math.cos(rad)
    sa = math.sin(rad)
    pts: list[Point] = []
    for k in range(steps):
        t = 2.0 * math.pi * k / steps
        lx = rx * math.cos(t)
        ly = ry * math.sin(t)
        pts.append((cx + lx * ca - ly * sa, cy + lx * sa + ly * ca))
    return pts


def sample_slot_polygon(cx: float, cy: float, width: float, height: float, angle_deg: float, steps_per_cap: int = 8) -> list[Point]:
    """Stadium/capsule polygon for OVAL pad or SLOT NPTH."""
    if abs(width - height) <= 1e-4:
        return sample_ellipse_polygon(cx, cy, width, height, angle_deg, steps=16)
    horizontal = width >= height
    long_d = max(width, height)
    short_d = min(width, height)
    r = (short_d / 2.0) / math.cos(math.pi / (steps_per_cap * 2))
    offset = max(0.0, long_d / 2.0 - short_d / 2.0)
    local_pts: list[Point] = []
    # Right / top semicircle
    for k in range(steps_per_cap + 1):
        a = -math.pi / 2.0 + math.pi * k / steps_per_cap
        px, py = offset + r * math.cos(a), r * math.sin(a)
        local_pts.append((px, py) if horizontal else (py, px))
    for k in range(steps_per_cap + 1):
        a = math.pi / 2.0 + math.pi * k / steps_per_cap
        px, py = -offset + r * math.cos(a), r * math.sin(a)
        local_pts.append((px, py) if horizontal else (py, px))
    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    return [(cx + lx * ca - ly * sa, cy + lx * sa + ly * ca) for lx, ly in local_pts]


def pad_polygon(
    cx: float,
    cy: float,
    width: float,
    height: float,
    angle_deg: float,
    pad_type: str,
    expand_mm: float = 0.0,
) -> list[Point]:
    w = max(0.0, width + 2.0 * expand_mm)
    h = max(0.0, height + 2.0 * expand_mm)
    if w <= 1e-6 or h <= 1e-6:
        return []
    pt = pad_type.upper()
    if pt in ("ELLIPSE", "CIRCLE", "ROUND"):
        return sample_ellipse_polygon(cx, cy, w, h, angle_deg, steps=16)
    if pt == "OVAL":
        return sample_slot_polygon(cx, cy, w, h, angle_deg, steps_per_cap=8)
    return oriented_rect_polygon(cx, cy, w, h, angle_deg)


def text_bbox_polygon(
    x: float,
    y: float,
    text: str,
    font_height_mm: float,
    angle_deg: float,
    origin: str = "CENTER_MIDDLE",
    stroke_width_mm: float = 0.15,
    mirror: bool = False,
) -> list[Point]:
    """Conservative text bounding polygon supporting multi-line, CJK width & mirror."""
    lines = [ln for ln in (text or "").splitlines()] or [""]
    max_units = 0.0
    for ln in lines:
        u = sum(1.0 if ord(ch) > 127 else 0.65 for ch in ln)
        max_units = max(max_units, u)
    w = max(font_height_mm * 0.65, max_units * font_height_mm) + stroke_width_mm
    h = max(0.4, font_height_mm * (1.2 * len(lines) - 0.2)) + stroke_width_mm
    ox, oy = 0.0, 0.0
    org = (origin or "CENTER_MIDDLE").upper()
    if "LEFT" in org:
        ox = -w / 2.0 if mirror else w / 2.0
    elif "RIGHT" in org:
        ox = w / 2.0 if mirror else -w / 2.0
    if "BOTTOM" in org:
        oy = h / 2.0
    elif "TOP" in org:
        oy = -h / 2.0
    rad = math.radians(angle_deg)
    ca = math.cos(rad)
    sa = math.sin(rad)
    cx = x + ox * ca - oy * sa
    cy = y + ox * sa + oy * ca
    return oriented_rect_polygon(cx, cy, w, h, angle_deg)


def bbox_of_points(pts: Sequence[Point]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def bboxes_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float], pad: float = 0.0) -> bool:
    return not (a[2] + pad < b[0] or b[2] + pad < a[0] or a[3] + pad < b[1] or b[3] + pad < a[1])
