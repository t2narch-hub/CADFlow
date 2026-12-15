"""Geometry, affine transforms, polyline joining, circle fitting, and Osnap helpers."""

from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

Point2D = Tuple[float, float]
Matrix6 = Tuple[float, float, float, float, float, float]

IDENTITY_MATRIX: Matrix6 = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mat_mul(m1: Matrix6, m2: Matrix6) -> Matrix6:
    """Multiply two PDF 2D affine matrices: result applies m1 then m2 (PDF cm order: m_new * ctm)."""
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


def apply_matrix(m: Matrix6, x: float, y: float) -> Point2D:
    """Transform a 2D point (x, y) by PDF affine matrix (a, b, c, d, e, f)."""
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def sample_cubic_bezier(
    p0: Point2D, p1: Point2D, p2: Point2D, p3: Point2D, steps: int = 8
) -> List[Point2D]:
    """Sample a cubic Bézier curve into `steps` segments (excluding p0, including p3)."""
    pts: List[Point2D] = []
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1.0 - t
        mt2 = mt * mt
        t2 = t * t
        x = (
            mt2 * mt * p0[0]
            + 3.0 * mt2 * t * p1[0]
            + 3.0 * mt * t2 * p2[0]
            + t2 * t * p3[0]
        )
        y = (
            mt2 * mt * p0[1]
            + 3.0 * mt2 * t * p1[1]
            + 3.0 * mt * t2 * p2[1]
            + t2 * t * p3[1]
        )
        pts.append((x, y))
    return pts


def shoelace_area(points: Sequence[Point2D]) -> float:
    """Compute unsigned polygon area via the shoelace formula."""
    n = len(points)
    if n < 3:
        return 0.0
    total = 0.0
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return abs(total) * 0.5


def compute_subpaths_metrics_mm(
    subpaths: Sequence[Sequence[Point2D]], pt_to_mm: float
) -> Tuple[float, float, Tuple[float, float, float, float]]:
    """Compute (area_mm2, min_dim_mm, bbox_pt) for one or more transformed PDF subpaths.

    Handles compound paths with holes (outer ring - inner hole) by subtracting smaller
    rings contained inside larger ones when multiple rings exist, falling back cleanly
    to bounding-box metrics for degenerate paths.
    """
    all_pts: List[Point2D] = []
    ring_areas_pt2: List[float] = []

    for sp in subpaths:
        if not sp:
            continue
        all_pts.extend(sp)
        if len(sp) >= 3:
            ring_areas_pt2.append(shoelace_area(sp))

    if not all_pts:
        return 0.0, 0.0, (0.0, 0.0, 0.0, 0.0)

    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    w_mm = (x1 - x0) * pt_to_mm
    h_mm = (y1 - y0) * pt_to_mm
    min_dim_mm = min(w_mm, h_mm)

    if ring_areas_pt2:
        # Sort descending; if a path is an outer boundary + cutout hole(s), compute net filled area
        ring_areas_pt2.sort(reverse=True)
        if len(ring_areas_pt2) == 1:
            area_pt2 = ring_areas_pt2[0]
        else:
            # Conservative: take sum of positive rings unless largest contains others (even-odd)
            largest = ring_areas_pt2[0]
            rest = sum(ring_areas_pt2[1:])
            if rest < largest * 0.99:
                area_pt2 = max(largest - rest, largest * 0.05)
            else:
                area_pt2 = sum(ring_areas_pt2)
    else:
        area_pt2 = (x1 - x0) * (y1 - y0)

    area_mm2 = area_pt2 * (pt_to_mm * pt_to_mm)
    return area_mm2, min_dim_mm, (x0, y0, x1, y1)


def try_fit_circle_from_beziers(
    beziers: Sequence[Tuple[Point2D, Point2D, Point2D, Point2D]],
    rel_tol: float = 0.015,
) -> Optional[Tuple[float, float, float]]:
    """Detect if 4 connected cubic Bézier curves form a true circle.

    Returns (cx, cy, radius) or None.
    """
    if len(beziers) != 4:
        return None
    # Verify closed chain
    for i in range(4):
        end_pt = beziers[i][3]
        next_start = beziers[(i + 1) % 4][0]
        if math.hypot(end_pt[0] - next_start[0], end_pt[1] - next_start[1]) > 1e-2:
            return None

    anchors = [b[0] for b in beziers]
    cx = sum(p[0] for p in anchors) / 4.0
    cy = sum(p[1] for p in anchors) / 4.0
    radii = [math.hypot(p[0] - cx, p[1] - cy) for p in anchors]
    r_avg = sum(radii) / 4.0
    if r_avg < 1e-4:
        return None

    # Check anchors and curve midpoints lie on the circle within rel_tol
    for r in radii:
        if abs(r - r_avg) > r_avg * rel_tol:
            return None

    for p0, p1, p2, p3 in beziers:
        # Midpoint at t=0.5
        mx = 0.125 * (p0[0] + 3 * p1[0] + 3 * p2[0] + p3[0])
        my = 0.125 * (p0[1] + 3 * p1[1] + 3 * p2[1] + p3[1])
        rm = math.hypot(mx - cx, my - cy)
        if abs(rm - r_avg) > r_avg * rel_tol:
            return None

    return (cx, cy, r_avg)


def join_segments_into_polylines(
    segments: Sequence[Tuple[Point2D, Point2D]], tol: float = 1e-3
) -> List[Tuple[List[Point2D], bool]]:
    """Join connected 2D line segments into continuous chains (points, is_closed).

    Uses a quantized endpoint bucket map for O(N) performance on heavy Revit/CAD sheets.
    """
    if not segments:
        return []

    inv_tol = 1.0 / max(tol, 1e-6)

    def key_of(pt: Point2D) -> Tuple[int, int]:
        return (int(round(pt[0] * inv_tol)), int(round(pt[1] * inv_tol)))

    # Filter out zero-length degenerate segments
    valid_segs: List[Tuple[Point2D, Point2D]] = []
    for p1, p2 in segments:
        if math.hypot(p2[0] - p1[0], p2[1] - p1[1]) > tol * 0.25:
            valid_segs.append((p1, p2))

    if not valid_segs:
        return []

    adj: Dict[Tuple[int, int], List[int]] = {}
    for idx, (p1, p2) in enumerate(valid_segs):
        k1, k2 = key_of(p1), key_of(p2)
        adj.setdefault(k1, []).append(idx)
        adj.setdefault(k2, []).append(idx)

    used = [False] * len(valid_segs)
    polylines: List[Tuple[List[Point2D], bool]] = []

    def extend_chain(chain: List[Point2D], at_end: bool) -> None:
        while True:
            tip = chain[-1] if at_end else chain[0]
            k_tip = key_of(tip)
            candidates = adj.get(k_tip, [])
            next_idx = -1
            for idx in candidates:
                if not used[idx]:
                    next_idx = idx
                    break
            if next_idx == -1:
                break
            used[next_idx] = True
            a, b = valid_segs[next_idx]
            if math.hypot(a[0] - tip[0], a[1] - tip[1]) <= math.hypot(b[0] - tip[0], b[1] - tip[1]):
                new_pt = b
            else:
                new_pt = a
            if at_end:
                chain.append(new_pt)
            else:
                chain.insert(0, new_pt)

    for idx, (p1, p2) in enumerate(valid_segs):
        if used[idx]:
            continue
        used[idx] = True
        chain: List[Point2D] = [p1, p2]
        extend_chain(chain, at_end=True)
        extend_chain(chain, at_end=False)

        is_closed = (
            len(chain) >= 4
            and math.hypot(chain[0][0] - chain[-1][0], chain[0][1] - chain[-1][1]) <= tol * 1.5
        )
        if is_closed:
            chain.pop()  # LWPOLYLINE with closed=True doesn't duplicate start vertex
        polylines.append((chain, is_closed))

    return polylines


def find_nearest_snap_point(
    target_pt: Point2D,
    snap_points: Sequence[Point2D],
    max_radius: float,
) -> Optional[Point2D]:
    """Find the closest vector snap point within max_radius."""
    tx, ty = target_pt
    best_pt: Optional[Point2D] = None
    best_d2 = max_radius * max_radius
    for px, py in snap_points:
        dx = px - tx
        dy = py - ty
        d2 = dx * dx + dy * dy
        if d2 < best_d2:
            best_d2 = d2
            best_pt = (px, py)
    return best_pt


class SpatialSnapIndex:
    """Fast 2D spatial hash grid for O(1) Osnap lookup during 60fps mouse movement."""

    def __init__(self, points: Sequence[Point2D], cell_size: float = 16.0) -> None:
        self._cell = max(cell_size, 1.0)
        self._grid: Dict[Tuple[int, int], List[Point2D]] = {}
        inv = 1.0 / self._cell
        for px, py in points:
            key = (int(math.floor(px * inv)), int(math.floor(py * inv)))
            self._grid.setdefault(key, []).append((px, py))

    def find_nearest(self, target_pt: Point2D, max_radius: float) -> Optional[Point2D]:
        tx, ty = target_pt
        inv = 1.0 / self._cell
        span = int(math.ceil(max_radius * inv))
        cx = int(math.floor(tx * inv))
        cy = int(math.floor(ty * inv))

        best_pt: Optional[Point2D] = None
        best_d2 = max_radius * max_radius
        for gx in range(cx - span, cx + span + 1):
            for gy in range(cy - span, cy + span + 1):
                bucket = self._grid.get((gx, gy))
                if not bucket:
                    continue
                for px, py in bucket:
                    dx = px - tx
                    dy = py - ty
                    d2 = dx * dx + dy * dy
                    if d2 < best_d2:
                        best_d2 = d2
                        best_pt = (px, py)
        return best_pt
