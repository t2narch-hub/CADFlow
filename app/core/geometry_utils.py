"""Geometry, affine transforms, polyline joining, circle fitting, and Osnap helpers."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

Point2D = Tuple[float, float]
Matrix6 = Tuple[float, float, float, float, float, float]
Segment2D = Tuple[float, float, float, float]  # (x1, y1, x2, y2)
Circle2D = Tuple[float, float, float]  # (cx, cy, r)
GridAxis2D = Tuple[str, float, float, float, str]  # (orientation 'V'|'H', coord, span_min, span_max, label)

IDENTITY_MATRIX: Matrix6 = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


@dataclass(frozen=True)
class SnapResult:
    """Result of an AutoCAD-style vector Osnap query."""

    point: Point2D
    kind: str  # "END", "INT", "QUA", "CEN", "MID", "PER", "GRID", "NEA"
    label: str = ""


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


def try_fit_circle_from_polyline(
    points: Sequence[Point2D],
    rel_tol: float = 0.04,
    min_vertices: int = 10,
    min_radius: float = 1.5,
) -> Optional[Circle2D]:
    """Detect if a closed polyline (e.g. 16–64 facet Revit/AutoCAD circle) forms a true circle.

    Returns (cx, cy, radius) or None.
    """
    n = len(points)
    if n < min_vertices:
        return None

    # Strip duplicated closing point if present
    pts = list(points)
    if math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 0.5:
        pts.pop()
    if len(pts) < min_vertices:
        return None

    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    bw = x1 - x0
    bh = y1 - y0
    if bw < min_radius * 2.0 or bh < min_radius * 2.0:
        return None
    aspect = bw / max(bh, 1e-6)
    if not (0.93 <= aspect <= 1.07):
        return None

    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    r_est = 0.25 * (bw + bh)
    if r_est < min_radius:
        return None

    max_err = max(r_est * rel_tol, 0.25)
    quad_mask = 0
    for px, py in pts:
        dx = px - cx
        dy = py - cy
        r = math.hypot(dx, dy)
        if abs(r - r_est) > max_err:
            return None
        if dx >= 0.0 and dy >= 0.0:
            quad_mask |= 1
        elif dx < 0.0 and dy >= 0.0:
            quad_mask |= 2
        elif dx < 0.0 and dy < 0.0:
            quad_mask |= 4
        else:
            quad_mask |= 8

    if quad_mask != 0xF:
        return None
    return (cx, cy, r_est)


def segment_intersection(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    x3: float,
    y3: float,
    x4: float,
    y4: float,
    tol_pt: float = 0.35,
) -> Optional[Point2D]:
    """Compute exact intersection of two 2D segments with small endpoint gap tolerance."""
    # Quick AABB reject
    if (
        max(x1, x2) + tol_pt < min(x3, x4)
        or max(x3, x4) + tol_pt < min(x1, x2)
        or max(y1, y2) + tol_pt < min(y3, y4)
        or max(y3, y4) + tol_pt < min(y1, y2)
    ):
        return None

    dx1 = x2 - x1
    dy1 = y2 - y1
    dx2 = x4 - x3
    dy2 = y4 - y3
    denom = dx1 * dy2 - dy1 * dx2
    if abs(denom) < 1e-9:
        return None

    len1 = math.hypot(dx1, dy1)
    len2 = math.hypot(dx2, dy2)
    if len1 < 1e-6 or len2 < 1e-6:
        return None
    # Reject near-collinear / shallow (< ~1.5 deg) grazing intersections
    sin_theta = abs(denom) / (len1 * len2)
    if sin_theta < 0.025:
        return None

    rx = x3 - x1
    ry = y3 - y1
    t = (rx * dy2 - ry * dx2) / denom
    u = (rx * dy1 - ry * dx1) / denom

    et = tol_pt / len1
    eu = tol_pt / len2
    if -et <= t <= 1.0 + et and -eu <= u <= 1.0 + eu:
        return (x1 + t * dx1, y1 + t * dy1)
    return None


def line_circle_intersections(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    cx: float,
    cy: float,
    r: float,
    tol_pt: float = 0.35,
) -> List[Point2D]:
    """Compute exact intersection point(s) between a segment and a circle."""
    dx = x2 - x1
    dy = y2 - y1
    a = dx * dx + dy * dy
    if a < 1e-9:
        return []
    fx = x1 - cx
    fy = y1 - cy
    b = 2.0 * (fx * dx + fy * dy)
    c = fx * fx + fy * fy - r * r
    disc = b * b - 4.0 * a * c
    if disc < -1e-6:
        # Check near-tangent touch within tol_pt
        len_seg = math.sqrt(a)
        t_closest = max(0.0, min(1.0, -(fx * dx + fy * dy) / a))
        px = x1 + t_closest * dx
        py = y1 + t_closest * dy
        dist = math.hypot(px - cx, py - cy)
        if abs(dist - r) <= tol_pt and dist > 1e-6:
            scale = r / dist
            return [(cx + (px - cx) * scale, cy + (py - cy) * scale)]
        return []

    disc = max(disc, 0.0)
    sqrt_d = math.sqrt(disc)
    inv_2a = 0.5 / a
    et = tol_pt / math.sqrt(a)
    out: List[Point2D] = []
    for t in ((-b - sqrt_d) * inv_2a, (-b + sqrt_d) * inv_2a):
        if -et <= t <= 1.0 + et:
            out.append((x1 + t * dx, y1 + t * dy))
    return out


def closest_point_on_segment(
    px: float,
    py: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> Tuple[Point2D, float, float]:
    """Return ((qx, qy), unclamped_t, dist_squared) projecting (px, py) onto segment."""
    dx = x2 - x1
    dy = y2 - y1
    len2 = dx * dx + dy * dy
    if len2 < 1e-12:
        ddx = px - x1
        ddy = py - y1
        return (x1, y1), 0.0, ddx * ddx + ddy * ddy
    t_raw = ((px - x1) * dx + (py - y1) * dy) / len2
    t = 0.0 if t_raw < 0.0 else (1.0 if t_raw > 1.0 else t_raw)
    qx = x1 + t * dx
    qy = y1 + t * dy
    ddx = px - qx
    ddy = py - qy
    return (qx, qy), t_raw, ddx * ddx + ddy * ddy


class SpatialVectorSnapIndex:
    """AutoCAD-grade 2D spatial index over full-page vector segments, circles & grid axes.

    Supports O(1) local on-demand Osnap calculation at 60fps (<0.5ms per cursor move)
    even on heavy A0 architectural/structural PDFs with 100,000+ vector strokes:
      - Tier 1: END (endpoints), INT (all-angle segment×segment, segment×circle, grid×segment)
      - Tier 2: QUA (circle quadrants), CEN (circle centers), MID (segment midpoints)
      - Tier 3: PER (perpendicular from Point 1 onto any line/grid), GRID (continuous grid axis)
      - Tier 4: NEA (nearest point on vector stroke at tighter radius, optional fallback)
    """

    def __init__(
        self,
        segments: Sequence[Segment2D],
        circles: Sequence[Circle2D] = (),
        extra_points: Sequence[Point2D] = (),
        grid_axes: Sequence[GridAxis2D] = (),
        cell_size: float = 24.0,
    ) -> None:
        self._cell = max(cell_size, 4.0)
        self._inv = 1.0 / self._cell
        self.segments: List[Segment2D] = list(segments)
        self.circles: List[Circle2D] = list(circles)
        self.grid_axes: List[GridAxis2D] = list(grid_axes)

        self._seg_grid: Dict[Tuple[int, int], List[int]] = {}
        self._circ_grid: Dict[Tuple[int, int], List[int]] = {}
        self._pt_grid: Dict[Tuple[int, int], List[Point2D]] = {}

        inv = self._inv
        seg_grid = self._seg_grid

        # Index segments using fast cell traversal along each line (avoids O(W*H) blowup on diagonals)
        for idx, (x1, y1, x2, y2) in enumerate(self.segments):
            gx1 = int(math.floor(x1 * inv))
            gy1 = int(math.floor(y1 * inv))
            gx2 = int(math.floor(x2 * inv))
            gy2 = int(math.floor(y2 * inv))
            if gx1 == gx2 and gy1 == gy2:
                seg_grid.setdefault((gx1, gy1), []).append(idx)
            elif gx1 == gx2:
                lo, hi = (gy1, gy2) if gy1 <= gy2 else (gy2, gy1)
                for gy in range(lo, hi + 1):
                    seg_grid.setdefault((gx1, gy), []).append(idx)
            elif gy1 == gy2:
                lo, hi = (gx1, gx2) if gx1 <= gx2 else (gx2, gx1)
                for gx in range(lo, hi + 1):
                    seg_grid.setdefault((gx, gy1), []).append(idx)
            else:
                steps = max(abs(gx2 - gx1), abs(gy2 - gy1))
                # Step along the segment and record traversed cells (deduplicated per segment)
                prev_k = None
                inv_steps = 1.0 / float(steps)
                dx = x2 - x1
                dy = y2 - y1
                for s in range(steps + 1):
                    t = s * inv_steps
                    k = (int(math.floor((x1 + dx * t) * inv)), int(math.floor((y1 + dy * t) * inv)))
                    if k != prev_k:
                        seg_grid.setdefault(k, []).append(idx)
                        prev_k = k

        # Index circles into overlapping bounding-box cells
        circ_grid = self._circ_grid
        for c_idx, (cx, cy, r) in enumerate(self.circles):
            gx0 = int(math.floor((cx - r) * inv))
            gx1 = int(math.floor((cx + r) * inv))
            gy0 = int(math.floor((cy - r) * inv))
            gy1 = int(math.floor((cy + r) * inv))
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    circ_grid.setdefault((gx, gy), []).append(c_idx)

        # Index extra isolated points (e.g. Bezier curve anchors)
        pt_grid = self._pt_grid
        for px, py in extra_points:
            key = (int(math.floor(px * inv)), int(math.floor(py * inv)))
            pt_grid.setdefault(key, []).append((px, py))

    def set_grid_axes(self, grid_axes: Sequence[GridAxis2D]) -> None:
        self.grid_axes = list(grid_axes)

    def find_nearest(self, target_pt: Point2D, max_radius: float) -> Optional[Point2D]:
        """Backwards-compatible helper returning just the snapped Point2D."""
        res = self.find_snap(target_pt, max_radius)
        return res.point if res is not None else None

    def find_snap(
        self,
        target_pt: Point2D,
        max_radius: float,
        ref_pt: Optional[Point2D] = None,
        enable_nearest: bool = False,
    ) -> Optional[SnapResult]:
        """Find best AutoCAD-style Osnap candidate within `max_radius` (in PDF pt)."""
        tx, ty = target_pt
        r = max(max_radius, 1e-4)
        r2 = r * r
        inv = self._inv

        gx0 = int(math.floor((tx - r) * inv))
        gx1 = int(math.floor((tx + r) * inv))
        gy0 = int(math.floor((ty - r) * inv))
        gy1 = int(math.floor((ty + r) * inv))

        # 1. Gather unique nearby segment indices (fast local AABB filter + cap for 60fps)
        seen_seg = set()
        local_segs: List[Tuple[float, Segment2D]] = []
        seg_grid = self._seg_grid
        segments = self.segments
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                bucket = seg_grid.get((gx, gy))
                if not bucket:
                    continue
                for s_idx in bucket:
                    if s_idx in seen_seg:
                        continue
                    seen_seg.add(s_idx)
                    seg = segments[s_idx]
                    x1, y1, x2, y2 = seg
                    if (
                        tx < min(x1, x2) - r
                        or tx > max(x1, x2) + r
                        or ty < min(y1, y2) - r
                        or ty > max(y1, y2) + r
                    ):
                        continue
                    _, _, d2 = closest_point_on_segment(tx, ty, x1, y1, x2, y2)
                    if d2 <= r2:
                        local_segs.append((d2, seg))

        if len(local_segs) > 64:
            local_segs.sort(key=lambda item: item[0])
            local_segs = local_segs[:64]

        # 2. Gather unique nearby circles
        seen_circ = set()
        local_circs: List[Circle2D] = []
        circ_grid = self._circ_grid
        circles = self.circles
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                bucket = circ_grid.get((gx, gy))
                if not bucket:
                    continue
                for c_idx in bucket:
                    if c_idx in seen_circ:
                        continue
                    seen_circ.add(c_idx)
                    cx, cy, cr = circles[c_idx]
                    if (
                        tx >= cx - cr - r
                        and tx <= cx + cr + r
                        and ty >= cy - cr - r
                        and ty <= cy + cr + r
                    ):
                        local_circs.append((cx, cy, cr))

        # 3. Gather nearby detected grid axes
        local_grids: List[GridAxis2D] = []
        for g in self.grid_axes:
            orient, coord, smin, smax, label = g
            if orient == "V":
                if abs(tx - coord) <= r and (smin - r <= ty <= smax + r):
                    local_grids.append(g)
            else:
                if abs(ty - coord) <= r and (smin - r <= tx <= smax + r):
                    local_grids.append(g)

        # ---- TIER 1: Exact ENDPOINTS & INTERSECTIONS (highest CAD priority) ----
        best_t1: Optional[SnapResult] = None
        best_t1_score = r2

        def consider_t1(px: float, py: float, kind: str, label: str = "") -> None:
            nonlocal best_t1, best_t1_score
            dx = px - tx
            dy = py - ty
            d2 = dx * dx + dy * dy
            if d2 > r2:
                return
            # Slight tie-break preference for INT over END when virtually coincident
            score = d2 * (0.94 if kind == "INT" else 1.0)
            if score < best_t1_score:
                best_t1_score = score
                best_t1 = SnapResult((px, py), kind, label)

        # Endpoints of nearby segments
        for _, (x1, y1, x2, y2) in local_segs:
            consider_t1(x1, y1, "END")
            consider_t1(x2, y2, "END")

        # Extra isolated points (Bezier endpoints)
        pt_grid = self._pt_grid
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                pb = pt_grid.get((gx, gy))
                if pb:
                    for px, py in pb:
                        consider_t1(px, py, "END")

        # Pairwise segment × segment intersections (cap at top 44 closest segments -> <= 946 pairs, <0.2ms)
        int_segs = [s for _, s in local_segs[:44]]
        n_int = len(int_segs)
        for i in range(n_int):
            x1, y1, x2, y2 = int_segs[i]
            for j in range(i + 1, n_int):
                x3, y3, x4, y4 = int_segs[j]
                ipt = segment_intersection(x1, y1, x2, y2, x3, y3, x4, y4)
                if ipt is not None:
                    consider_t1(ipt[0], ipt[1], "INT")

        # Segment × Circle intersections (e.g. Grid line meeting Grid Bubble circle!)
        for cx, cy, cr in local_circs:
            for x1, y1, x2, y2 in int_segs:
                for ipt in line_circle_intersections(x1, y1, x2, y2, cx, cy, cr):
                    consider_t1(ipt[0], ipt[1], "INT")

        # Grid Axis × Grid Axis & Grid Axis × Perpendicular/Cross Segment intersections
        if local_grids:
            v_grids = [g for g in local_grids if g[0] == "V"]
            h_grids = [g for g in local_grids if g[0] == "H"]
            for _, vx, _, _, vlbl in v_grids:
                for _, hy, _, _, hlbl in h_grids:
                    consider_t1(vx, hy, "INT", f"{vlbl}×{hlbl}")
            for orient, coord, smin, smax, glbl in local_grids:
                gx1_l, gy1_l, gx2_l, gy2_l = (
                    (coord, smin, coord, smax) if orient == "V" else (smin, coord, smax, coord)
                )
                for x1, y1, x2, y2 in int_segs:
                    ipt = segment_intersection(gx1_l, gy1_l, gx2_l, gy2_l, x1, y1, x2, y2)
                    if ipt is not None:
                        consider_t1(ipt[0], ipt[1], "INT", glbl)

        if best_t1 is not None:
            return best_t1

        # ---- TIER 2: Circle QUADRANTS, CENTERS & Segment MIDPOINTS ----
        best_t2: Optional[SnapResult] = None
        best_t2_d2 = r2

        def consider_t2(px: float, py: float, kind: str) -> None:
            nonlocal best_t2, best_t2_d2
            dx = px - tx
            dy = py - ty
            d2 = dx * dx + dy * dy
            if d2 < best_t2_d2:
                best_t2_d2 = d2
                best_t2 = SnapResult((px, py), kind)

        for cx, cy, cr in local_circs:
            consider_t2(cx, cy, "CEN")
            consider_t2(cx + cr, cy, "QUA")
            consider_t2(cx - cr, cy, "QUA")
            consider_t2(cx, cy + cr, "QUA")
            consider_t2(cx, cy - cr, "QUA")

        for _, (x1, y1, x2, y2) in local_segs:
            if (x2 - x1) * (x2 - x1) + (y2 - y1) * (y2 - y1) >= 4.0:
                consider_t2(0.5 * (x1 + x2), 0.5 * (y1 + y2), "MID")

        if best_t2 is not None:
            return best_t2

        # ---- TIER 3: PERPENDICULAR (from Point 1) & Continuous GRID AXIS ----
        best_t3: Optional[SnapResult] = None
        best_t3_d2 = r2

        if ref_pt is not None:
            rx, ry = ref_pt
            # Perpendicular foot from ref_pt onto any nearby segment
            for _, (x1, y1, x2, y2) in local_segs:
                qpt, t_raw, _ = closest_point_on_segment(rx, ry, x1, y1, x2, y2)
                if 0.0 <= t_raw <= 1.0:
                    dx = qpt[0] - tx
                    dy = qpt[1] - ty
                    d2 = dx * dx + dy * dy
                    # Ignore trivial zero-distance snap back onto ref_pt itself
                    if d2 < best_t3_d2 and math.hypot(qpt[0] - rx, qpt[1] - ry) > 1.0:
                        best_t3_d2 = d2
                        best_t3 = SnapResult(qpt, "PER")

            # Perpendicular onto detected continuous Grid Axis (works even inside dash gaps!)
            for orient, coord, smin, smax, glbl in local_grids:
                if orient == "V":
                    qpt = (coord, ry)
                    in_span = smin - r <= ry <= smax + r
                else:
                    qpt = (rx, coord)
                    in_span = smin - r <= rx <= smax + r
                if in_span:
                    dx = qpt[0] - tx
                    dy = qpt[1] - ty
                    d2 = dx * dx + dy * dy
                    if d2 < best_t3_d2 and math.hypot(qpt[0] - rx, qpt[1] - ry) > 1.0:
                        best_t3_d2 = d2
                        best_t3 = SnapResult(qpt, "PER", glbl)

        if best_t3 is not None:
            return best_t3

        # Continuous Grid Axis snap (even inside dash gaps when picking Point 1 or Point 2)
        grid_r = r * 0.85
        grid_r2 = grid_r * grid_r
        best_grid: Optional[SnapResult] = None
        best_grid_d2 = grid_r2
        for orient, coord, smin, smax, glbl in local_grids:
            if orient == "V":
                py = max(smin, min(smax, ty))
                d2 = (coord - tx) ** 2 + (py - ty) ** 2
                if d2 < best_grid_d2:
                    best_grid_d2 = d2
                    best_grid = SnapResult((coord, py), "GRID", glbl)
            else:
                px = max(smin, min(smax, tx))
                d2 = (px - tx) ** 2 + (coord - ty) ** 2
                if d2 < best_grid_d2:
                    best_grid_d2 = d2
                    best_grid = SnapResult((px, coord), "GRID", glbl)

        if best_grid is not None:
            return best_grid

        # ---- TIER 4: Optional NEAREST fallback (tighter radius 0.55 * R) ----
        if enable_nearest and local_segs:
            nea_r2 = (r * 0.55) ** 2
            best_nea: Optional[SnapResult] = None
            best_nea_d2 = nea_r2
            for _, (x1, y1, x2, y2) in local_segs:
                qpt, _, d2 = closest_point_on_segment(tx, ty, x1, y1, x2, y2)
                if d2 < best_nea_d2:
                    best_nea_d2 = d2
                    best_nea = SnapResult(qpt, "NEA")
            if best_nea is not None:
                return best_nea

        return None

