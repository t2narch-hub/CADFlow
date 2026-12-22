"""PDF page analyzer: sheet sizing, scan detection, solid fill grouping, and vector Osnap extraction."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pymupdf as fitz

from app.core.geometry_utils import (
    Circle2D,
    Point2D,
    Segment2D,
    compute_subpaths_metrics_mm,
    sample_cubic_bezier,
    try_fit_circle_from_beziers,
    try_fit_circle_from_polyline,
)
from app.core.progress import CancelCheck, SubProgressCallback, TaskCancelledError
from app.models import (
    PT_TO_MM,
    HatchSettings,
    PageConfig,
    ScaleSettings,
    SolidColorGroup,
    SolidFillItem,
    detect_paper_size_name,
    is_white_rgb,
    quantize_rgb,
    rgb_to_hex,
)


def _extract_subpaths_from_drawing(drawing: dict) -> List[List[Point2D]]:
    """Convert a PyMuPDF drawing dict's `items` into 2D polygon subpaths (in upright page pt)."""
    subpaths: List[List[Point2D]] = []
    current: List[Point2D] = []

    for item in drawing.get("items", []):
        op = item[0]
        if op == "l":
            p1, p2 = item[1], item[2]
            if not current or (
                abs(current[-1][0] - p1.x) > 0.05 or abs(current[-1][1] - p1.y) > 0.05
            ):
                if current:
                    subpaths.append(current)
                current = [(p1.x, p1.y), (p2.x, p2.y)]
            else:
                current.append((p2.x, p2.y))
        elif op == "re":
            r = item[1]
            if current:
                subpaths.append(current)
                current = []
            subpaths.append(
                [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)]
            )
        elif op == "qu":
            q = item[1]
            if current:
                subpaths.append(current)
                current = []
            subpaths.append(
                [(q.ul.x, q.ul.y), (q.ur.x, q.ur.y), (q.lr.x, q.lr.y), (q.ll.x, q.ll.y)]
            )
        elif op == "c":
            p0, p1, p2, p3 = item[1], item[2], item[3], item[4]
            if not current or (
                abs(current[-1][0] - p0.x) > 0.05 or abs(current[-1][1] - p0.y) > 0.05
            ):
                if current:
                    subpaths.append(current)
                current = [(p0.x, p0.y)]
            current.extend(
                sample_cubic_bezier(
                    (p0.x, p0.y), (p1.x, p1.y), (p2.x, p2.y), (p3.x, p3.y), steps=6
                )
            )

    if current:
        subpaths.append(current)
    return subpaths


def _normalize_fill_color(raw_fill) -> Tuple[float, float, float]:
    """Normalize PyMuPDF fill color (None, float, 1/3/4-tuple) to RGB floats in 0..1."""
    if raw_fill is None:
        return (0.0, 0.0, 0.0)
    if isinstance(raw_fill, (int, float)):
        v = float(raw_fill)
        return (v, v, v)
    if len(raw_fill) == 1:
        v = float(raw_fill[0])
        return (v, v, v)
    if len(raw_fill) == 3:
        return (float(raw_fill[0]), float(raw_fill[1]), float(raw_fill[2]))
    if len(raw_fill) == 4:
        c, m, y, k = [float(v) for v in raw_fill]
        r = (1.0 - c) * (1.0 - k)
        g = (1.0 - m) * (1.0 - k)
        b = (1.0 - y) * (1.0 - k)
        return (r, g, b)
    return (0.0, 0.0, 0.0)


def analyze_pdf(
    pdf_path: str,
    progress_cb: Optional[SubProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
) -> List[PageConfig]:
    """Analyze all pages of a PDF file and return initialized PageConfig objects."""
    if cancel_check and cancel_check():
        raise TaskCancelledError()
    resolved = str(Path(pdf_path).resolve())
    pdf_name = Path(resolved).name
    pages_out: List[PageConfig] = []

    doc = fitz.open(resolved)
    try:
        total_pages = max(len(doc), 1)
        for idx in range(len(doc)):
            if cancel_check and cancel_check():
                raise TaskCancelledError()
            p_base = idx / float(total_pages)
            p_span = 1.0 / float(total_pages)
            if progress_cb:
                progress_cb(p_base + p_span * 0.05, f"{pdf_name} · P{idx + 1}/{total_pages}: Reading geometry")

            page = doc[idx]
            rect = page.rect
            width_pt = float(rect.width)
            height_pt = float(rect.height)
            width_mm = width_pt * PT_TO_MM
            height_mm = height_pt * PT_TO_MM
            page_area_mm2 = max(width_mm * height_mm, 1.0)
            sheet_name = detect_paper_size_name(width_mm, height_mm)

            drawings = page.get_drawings()
            if cancel_check and cancel_check():
                raise TaskCancelledError()
            images = page.get_images(full=True)
            text_dict = page.get_text("dict")
            text_blocks = [
                b for b in text_dict.get("blocks", []) if b.get("type") == 0
            ]

            vector_count = len(drawings)
            image_count = len(images)
            text_count = len(text_blocks)

            # Detect raster-only / scanned pages
            is_scan = False
            if image_count >= 1 and vector_count < 15:
                # Verify if an embedded image covers a significant portion of the page
                img_area_max = 0.0
                for info in page.get_image_info(xrefs=False):
                    bbox = info.get("bbox")
                    if bbox:
                        iw = max(0.0, bbox[2] - bbox[0])
                        ih = max(0.0, bbox[3] - bbox[1])
                        img_area_max = max(img_area_max, iw * ih)
                if vector_count == 0 or img_area_max >= (width_pt * height_pt * 0.45):
                    is_scan = True

            solid_fills: List[SolidFillItem] = []
            color_buckets: Dict[str, SolidColorGroup] = {}

            step_every = max(400, vector_count // 18) if vector_count > 0 else 400
            if progress_cb:
                progress_cb(
                    p_base + p_span * 0.30,
                    f"{pdf_name} · P{idx + 1}/{total_pages}: Detecting solid hatches ({vector_count:,} vectors)",
                )

            for d_idx, d in enumerate(drawings):
                if d_idx % step_every == 0:
                    if cancel_check and cancel_check():
                        raise TaskCancelledError()
                    if progress_cb and vector_count > 0:
                        frac = p_base + p_span * (0.30 + 0.65 * (d_idx / float(vector_count)))
                        progress_cb(
                            frac,
                            f"{pdf_name} · P{idx + 1}/{total_pages}: Analyzing fills ({d_idx:,}/{vector_count:,})",
                        )
                fill_raw = d.get("fill")
                if fill_raw is None:
                    continue

                rgb_f = _normalize_fill_color(fill_raw)
                rgb_255 = quantize_rgb(rgb_f)
                color_hex = rgb_to_hex(rgb_255)
                white_flag = is_white_rgb(rgb_255)
                opacity = d.get("fill_opacity")
                opacity_f = 1.0 if opacity is None else float(opacity)
                semi_flag = opacity_f < 0.98
                has_stroke = d.get("color") is not None

                subpaths = _extract_subpaths_from_drawing(d)
                area_mm2, min_dim_mm, bbox_pt = compute_subpaths_metrics_mm(
                    subpaths, PT_TO_MM
                )
                if area_mm2 <= 1e-4:
                    continue

                # Ignore full-page background white sheet rectangles (>92% of page)
                if white_flag and area_mm2 >= page_area_mm2 * 0.92:
                    continue

                flat_pts: List[Point2D] = subpaths[0] if subpaths else []
                item = SolidFillItem(
                    rect_pt=bbox_pt,
                    area_mm2=area_mm2,
                    min_dim_mm=min_dim_mm,
                    rgb_255=rgb_255,
                    color_hex=color_hex,
                    opacity=opacity_f,
                    has_stroke=has_stroke,
                    is_white=white_flag,
                    is_semi_transparent=semi_flag,
                    layer_name=d.get("layer"),
                    points_pt=flat_pts,
                )
                solid_fills.append(item)

                # Aggregate color groups (only count non-tiny fills in the color summary
                # or include all so user sees accurate breakdown)
                if color_hex not in color_buckets:
                    color_buckets[color_hex] = SolidColorGroup(
                        color_hex=color_hex,
                        rgb_255=rgb_255,
                        count=0,
                        total_area_mm2=0.0,
                        area_pct=0.0,
                        is_white=white_flag,
                        has_semi_transparent=semi_flag,
                        remove_enabled=not white_flag,
                    )
                grp = color_buckets[color_hex]
                grp.count += 1
                grp.total_area_mm2 += area_mm2
                if semi_flag:
                    grp.has_semi_transparent = True

            groups = list(color_buckets.values())
            for g in groups:
                g.area_pct = min(100.0, (g.total_area_mm2 / page_area_mm2) * 100.0)
            groups.sort(key=lambda g: (g.is_white, -g.total_area_mm2))

            hatch_cfg = HatchSettings()
            hatch_cfg.kept_color_hexes = {
                g.color_hex for g in groups if not g.remove_enabled
            }

            pages_out.append(
                PageConfig(
                    pdf_path=resolved,
                    page_index=idx,
                    width_pt=width_pt,
                    height_pt=height_pt,
                    rotation=int(page.rotation),
                    sheet_name=sheet_name,
                    selected=not is_scan,
                    is_scan=is_scan,
                    vector_count=vector_count,
                    image_count=image_count,
                    text_count=text_count,
                    solid_fills=solid_fills,
                    color_groups=groups,
                    scale=ScaleSettings(scale_denominator=100.0, unit="mm"),
                    hatch=hatch_cfg,
                )
            )
    finally:
        doc.close()

    return pages_out


def extract_page_snap_points(
    pdf_path: str, page_index: int, max_points: int = 16000
) -> List[Point2D]:
    """Extract deduplicated vector endpoints + orthogonal line intersections (in upright page pt)."""
    doc = fitz.open(pdf_path)
    pts_set = set()
    h_segs: List[Tuple[float, float, float]] = []  # (y, x0, x1)
    v_segs: List[Tuple[float, float, float]] = []  # (x, y0, y1)
    try:
        page = doc[page_index]
        for d in page.get_drawings():
            for item in d.get("items", []):
                op = item[0]
                if op == "l":
                    p1, p2 = item[1], item[2]
                    x1, y1 = round(p1.x, 2), round(p1.y, 2)
                    x2, y2 = round(p2.x, 2), round(p2.y, 2)
                    pts_set.add((x1, y1))
                    pts_set.add((x2, y2))
                    # Collect long horizontal/vertical lines (gridlines, dimension ticks, walls)
                    if abs(y1 - y2) <= 0.15 and abs(x2 - x1) >= 12.0 and len(h_segs) < 600:
                        h_segs.append((0.5 * (y1 + y2), min(x1, x2), max(x1, x2)))
                    elif abs(x1 - x2) <= 0.15 and abs(y2 - y1) >= 12.0 and len(v_segs) < 600:
                        v_segs.append((0.5 * (x1 + x2), min(y1, y2), max(y1, y2)))
                elif op == "re":
                    r = item[1]
                    pts_set.add((round(r.x0, 2), round(r.y0, 2)))
                    pts_set.add((round(r.x1, 2), round(r.y0, 2)))
                    pts_set.add((round(r.x1, 2), round(r.y1, 2)))
                    pts_set.add((round(r.x0, 2), round(r.y1, 2)))
                elif op == "c":
                    p0, p3 = item[1], item[4]
                    pts_set.add((round(p0.x, 2), round(p0.y, 2)))
                    pts_set.add((round(p3.x, 2), round(p3.y, 2)))
            if len(pts_set) >= max_points:
                break

        # Compute exact orthogonal intersections (e.g. Grid A × Grid 1, dim line × extension line)
        for hy, hx0, hx1 in h_segs:
            for vx, vy0, vy1 in v_segs:
                if hx0 - 0.5 <= vx <= hx1 + 0.5 and vy0 - 0.5 <= hy <= vy1 + 0.5:
                    pts_set.add((round(vx, 2), round(hy, 2)))
                    if len(pts_set) >= max_points + 4000:
                        break
            if len(pts_set) >= max_points + 4000:
                break
    finally:
        doc.close()
    return list(pts_set)


_GRID_LAYER_KEYWORDS = ("grid", "axis", "truc", "luoi", "s-grid", "a-grid", "gl-", "gr-")


@dataclass
class PageVectorSnapData:
    """Full-page vector geometry extracted for AutoCAD-style Osnap & Grid Detection."""

    segments: List[Segment2D] = field(default_factory=list)
    circles: List[Circle2D] = field(default_factory=list)
    extra_points: List[Point2D] = field(default_factory=list)
    grid_layer_segments: List[Segment2D] = field(default_factory=list)
    page_width_pt: float = 0.0
    page_height_pt: float = 0.0


def extract_page_vector_snap_data(
    pdf_path: str,
    page_index: int,
    cancel_check: Optional[CancelCheck] = None,
    progress_cb: Optional[SubProgressCallback] = None,
    min_seg_len_pt: float = 0.45,
    soft_seg_budget: int = 220000,
) -> PageVectorSnapData:
    """Extract 100% of stroked vector segments, circles & curve anchors from a PDF page.

    Key design guarantees vs legacy point-cloud snap:
      - NEVER breaks early (so Grid Lines, Grid Bubbles & Dimensions at the end of heavy A0
        Revit/AutoCAD PDF streams are always captured in full).
      - Skips pure solid-fill hatch polygons (``stroke is None``) except thin filled line-rects.
      - Keeps full float64 precision (no 0.01 pt rounding jitter).
      - Fits circles from both cubic Bézier chains (2/3/4/8 arcs) and closed polylines
        (10–128 facets) so Grid Bubbles work regardless of CAD PDF driver.
    """
    if cancel_check and cancel_check():
        raise TaskCancelledError()

    doc = fitz.open(pdf_path)
    segments: List[Segment2D] = []
    circles: List[Circle2D] = []
    extra_points: List[Point2D] = []
    grid_layer_segments: List[Segment2D] = []
    min_len2 = min_seg_len_pt * min_seg_len_pt
    long_min_len2 = 16.0  # 4.0 pt fallback threshold only if sheet exceeds 220k segments

    try:
        page = doc[page_index]
        page_w = float(page.rect.width)
        page_h = float(page.rect.height)
        drawings = page.get_drawings()
        total_d = len(drawings)
        step_every = max(500, total_d // 16) if total_d > 0 else 500

        for idx_d, d in enumerate(drawings):
            if idx_d % step_every == 0:
                if cancel_check and cancel_check():
                    raise TaskCancelledError()
                if progress_cb and total_d > 0:
                    progress_cb(0.05 + 0.85 * (idx_d / float(total_d)), "Indexing vector Osnap")

            items = d.get("items")
            if not items:
                continue

            stroke_raw = d.get("color")
            layer_name = (d.get("layer") or "").lower()
            is_grid_layer = bool(layer_name) and any(
                kw in layer_name for kw in _GRID_LAYER_KEYWORDS
            )

            # Skip pure fill-only solid hatches, EXCEPT thin filled rectangles plotted as lines
            if stroke_raw is None:
                if len(items) == 1 and items[0][0] == "re":
                    r = items[0][1]
                    rw = abs(float(r.x1) - float(r.x0))
                    rh = abs(float(r.y1) - float(r.y0))
                    if min(rw, rh) <= 1.6 and max(rw, rh) >= 10.0:
                        if rw >= rh:
                            ym = 0.5 * (float(r.y0) + float(r.y1))
                            seg = (float(r.x0), ym, float(r.x1), ym)
                        else:
                            xm = 0.5 * (float(r.x0) + float(r.x1))
                            seg = (xm, float(r.y0), xm, float(r.y1))
                        segments.append(seg)
                        if is_grid_layer:
                            grid_layer_segments.append(seg)
                continue

            cur_min_len2 = long_min_len2 if len(segments) >= soft_seg_budget else min_len2

            bezier_run: List[Tuple[Point2D, Point2D, Point2D, Point2D]] = []
            poly_pts: List[Point2D] = []
            poly_valid = True

            def _flush_beziers() -> None:
                if not bezier_run:
                    return
                fitted = try_fit_circle_from_beziers(bezier_run)
                if fitted is None and len(bezier_run) in (2, 3, 4, 8):
                    sampled: List[Point2D] = [bezier_run[0][0]]
                    for b0, b1, b2, b3 in bezier_run:
                        sampled.extend(sample_cubic_bezier(b0, b1, b2, b3, steps=4))
                    fitted = try_fit_circle_from_polyline(
                        sampled, rel_tol=0.04, min_vertices=8, min_radius=1.5
                    )
                if fitted is not None:
                    circles.append(fitted)
                    for b0, _, _, b3 in bezier_run:
                        extra_points.append(b0)
                        extra_points.append(b3)
                else:
                    for b0, b1, b2, b3 in bezier_run:
                        extra_points.append(b0)
                        extra_points.append(b3)
                        # Add 2-chord approximation for larger curves so intersections snap cleanly
                        chord2 = (b3[0] - b0[0]) ** 2 + (b3[1] - b0[1]) ** 2
                        if chord2 >= 2.25:
                            mx = 0.125 * (b0[0] + 3.0 * b1[0] + 3.0 * b2[0] + b3[0])
                            my = 0.125 * (b0[1] + 3.0 * b1[1] + 3.0 * b2[1] + b3[1])
                            segments.append((b0[0], b0[1], mx, my))
                            segments.append((mx, my, b3[0], b3[1]))
                bezier_run.clear()

            def _add_seg(x1: float, y1: float, x2: float, y2: float) -> None:
                dx = x2 - x1
                dy = y2 - y1
                if dx * dx + dy * dy >= cur_min_len2:
                    seg = (x1, y1, x2, y2)
                    segments.append(seg)
                    if is_grid_layer:
                        grid_layer_segments.append(seg)

            for item in items:
                op = item[0]
                if op == "c":
                    poly_valid = False
                    bezier_run.append(
                        (
                            (float(item[1].x), float(item[1].y)),
                            (float(item[2].x), float(item[2].y)),
                            (float(item[3].x), float(item[3].y)),
                            (float(item[4].x), float(item[4].y)),
                        )
                    )
                    continue

                _flush_beziers()

                if op == "l":
                    x1, y1 = float(item[1].x), float(item[1].y)
                    x2, y2 = float(item[2].x), float(item[2].y)
                    _add_seg(x1, y1, x2, y2)
                    if poly_valid and len(poly_pts) <= 130:
                        if not poly_pts:
                            poly_pts.append((x1, y1))
                            poly_pts.append((x2, y2))
                        elif (
                            abs(poly_pts[-1][0] - x1) <= 0.35
                            and abs(poly_pts[-1][1] - y1) <= 0.35
                        ):
                            poly_pts.append((x2, y2))
                        else:
                            poly_valid = False
                elif op == "re":
                    poly_valid = False
                    r = item[1]
                    rx0, ry0 = float(r.x0), float(r.y0)
                    rx1, ry1 = float(r.x1), float(r.y1)
                    _add_seg(rx0, ry0, rx1, ry0)
                    _add_seg(rx1, ry0, rx1, ry1)
                    _add_seg(rx1, ry1, rx0, ry1)
                    _add_seg(rx0, ry1, rx0, ry0)
                elif op == "qu":
                    poly_valid = False
                    q = item[1]
                    pts_q = (
                        (float(q.ul.x), float(q.ul.y)),
                        (float(q.ur.x), float(q.ur.y)),
                        (float(q.lr.x), float(q.lr.y)),
                        (float(q.ll.x), float(q.ll.y)),
                    )
                    for i_q in range(4):
                        a_q = pts_q[i_q]
                        b_q = pts_q[(i_q + 1) % 4]
                        _add_seg(a_q[0], a_q[1], b_q[0], b_q[1])

            _flush_beziers()

            # Check if this stroked drawing was a tessellated closed polyline circle (e.g. Revit grid bubble)
            if poly_valid and 10 <= len(poly_pts) <= 129:
                if math.hypot(poly_pts[0][0] - poly_pts[-1][0], poly_pts[0][1] - poly_pts[-1][1]) <= 0.6:
                    c_fit = try_fit_circle_from_polyline(poly_pts)
                    if c_fit is not None:
                        circles.append(c_fit)

        if progress_cb:
            progress_cb(1.0, f"Indexed {len(segments):,} strokes · {len(circles):,} circles")

    finally:
        doc.close()

    return PageVectorSnapData(
        segments=segments,
        circles=circles,
        extra_points=extra_points,
        grid_layer_segments=grid_layer_segments,
        page_width_pt=page_w,
        page_height_pt=page_h,
    )

