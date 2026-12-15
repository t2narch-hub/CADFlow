"""PDF page analyzer: sheet sizing, scan detection, solid fill grouping, and vector Osnap extraction."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pymupdf as fitz

from app.core.geometry_utils import (
    Point2D,
    compute_subpaths_metrics_mm,
    sample_cubic_bezier,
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
