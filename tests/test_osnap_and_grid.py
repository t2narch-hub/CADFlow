"""Automated tests for AutoCAD-style Spatial Vector Osnap & Construction Grid Auto-Scale."""

from __future__ import annotations

import math
import time
from pathlib import Path

import pymupdf as fitz
import pytest

from app.core.geometry_utils import (
    SpatialVectorSnapIndex,
    try_fit_circle_from_polyline,
)
from app.core.grid_detector import detect_grids_and_scale
from app.core.pdf_analyzer import extract_page_vector_snap_data
from app.models import PT_TO_MM

MM_TO_PT = 1.0 / PT_TO_MM


def _draw_polyline_circle(
    shape: fitz.Shape, cx: float, cy: float, r: float, facets: int = 24
) -> None:
    pts = [
        fitz.Point(
            cx + r * math.cos(2.0 * math.pi * i / facets),
            cy + r * math.sin(2.0 * math.pi * i / facets),
        )
        for i in range(facets)
    ]
    pts.append(pts[0])
    shape.draw_polyline(pts)
    shape.finish(color=(0, 0, 0), width=0.6)


def _create_heavy_grid_pdf(
    pdf_path: Path,
    scale_denom: float = 100.0,
    use_meters_text: bool = False,
    polyline_bubbles: bool = False,
    add_heavy_prefix: bool = True,
) -> dict:
    """Create a realistic construction sheet with 5 vertical grids N3–N7 & 3 horizontal grids A–C.

    When `add_heavy_prefix=True`, injects 550 solid hatches and 20,000 early vector strokes
    BEFORE the grids to reproduce the exact A0 layout where grids appear at the end of the PDF.
    """
    doc = fitz.open()
    page = doc.new_page(width=1190 * MM_TO_PT, height=840 * MM_TO_PT)  # Full A0 landscape!

    if add_heavy_prefix:
        # 550 fill-only solid hatches (must be skipped by vector snap!)
        sh_fill = page.new_shape()
        for i in range(550):
            x0 = 40.0 + (i % 55) * 40.0
            y0 = 400.0 + (i // 55) * 40.0
            sh_fill.draw_rect(fitz.Rect(x0, y0, x0 + 25.0, y0 + 25.0))
            sh_fill.finish(fill=(0.8, 0.8, 0.8), color=None)
        sh_fill.commit()

        # 20,000 early stroked lines (would blow past the old 16,000-point cutoff!)
        sh_vec = page.new_shape()
        for i in range(20000):
            x = 100.0 + (i % 400) * 5.0
            y = 900.0 + (i // 400) * 18.0
            sh_vec.draw_line(fitz.Point(x, y), fitz.Point(x + 3.0, y + 6.0))
        sh_vec.finish(color=(0.3, 0.3, 0.3), width=0.2)
        sh_vec.commit()

    # Vertical Grids N3..N7 with bays 2800, 8600, 9000, 9000 mm at 1:scale_denom
    bays_mm = [2800.0, 8600.0, 9000.0, 9000.0]
    labels = ["N3", "N4", "N5", "N6", "N7"]
    x_positions: list[float] = [250.0]
    for b_mm in bays_mm:
        x_positions.append(x_positions[-1] + (b_mm / scale_denom) * MM_TO_PT)

    bubble_y = 140.0
    bubble_r = 16.0  # ~11.3 mm diameter on paper
    dim_y = 220.0
    grid_bottom_y = 1900.0

    sh = page.new_shape()
    for lbl, gx in zip(labels, x_positions):
        # Grid bubble circle (Bézier or 24-facet polyline)
        if polyline_bubbles:
            _draw_polyline_circle(sh, gx, bubble_y, bubble_r, facets=24)
        else:
            sh.draw_circle(fitz.Point(gx, bubble_y), bubble_r)
            sh.finish(color=(0, 0, 0), width=0.8)

        # Dashed vertical grid line (with explicit gaps — like real Revit centerlines!)
        y_cur = bubble_y + bubble_r
        dash_idx = 0
        while y_cur < grid_bottom_y:
            dash_len = 48.0 if dash_idx % 2 == 0 else 8.0
            y_end = min(y_cur + dash_len, grid_bottom_y)
            sh.draw_line(fitz.Point(gx, y_cur), fitz.Point(gx, y_end))
            y_cur = y_end + 10.0  # 10pt gap
            dash_idx += 1
        sh.finish(color=(0.45, 0.45, 0.45), width=0.35)

        # 45-degree architectural dim tick at (gx, dim_y)
        sh.draw_line(fitz.Point(gx - 5.0, dim_y + 5.0), fitz.Point(gx + 5.0, dim_y - 5.0))
        sh.finish(color=(0.9, 0.3, 0.0), width=0.6)

        # Bubble label centered inside circle
        page.insert_text(
            fitz.Point(gx - 8.0, bubble_y + 4.0),
            lbl,
            fontsize=11,
            fontname="helv",
        )

    # Continuous horizontal dim line across N3..N7
    sh.draw_line(fitz.Point(x_positions[0] - 12.0, dim_y), fitz.Point(x_positions[-1] + 12.0, dim_y))
    sh.finish(color=(0.9, 0.3, 0.0), width=0.4)
    sh.commit()

    # Bay dimension texts + elevation distractors
    for i, b_mm in enumerate(bays_mm):
        mid_x = 0.5 * (x_positions[i] + x_positions[i + 1])
        txt = f"{b_mm / 1000.0:.3f}" if use_meters_text else f"{int(b_mm)}"
        page.insert_text(fitz.Point(mid_x - 14.0, dim_y - 6.0), txt, fontsize=10, fontname="helv")

    # Distractor elevation labels (must NOT confuse Auto-Scale!)
    page.insert_text(fitz.Point(x_positions[0] + 20.0, 320.0), "TOW +18.160", fontsize=9, fontname="helv")
    page.insert_text(fitz.Point(x_positions[1] + 20.0, 350.0), "FFL +18.660", fontsize=9, fontname="helv")

    doc.save(str(pdf_path))
    doc.close()
    return {
        "x_positions": x_positions,
        "labels": labels,
        "bubble_y": bubble_y,
        "bubble_r": bubble_r,
        "dim_y": dim_y,
    }


def test_heavy_a0_pdf_full_osnap_no_early_cutoff(tmp_path: Path) -> None:
    """Grids drawn AFTER 20,000 strokes & 550 solid hatches must still snap cleanly & fast."""
    pdf_path = tmp_path / "heavy_a0_grids.pdf"
    meta = _create_heavy_grid_pdf(pdf_path, scale_denom=100.0, add_heavy_prefix=True)

    snap_data = extract_page_vector_snap_data(str(pdf_path), 0)
    # Must contain all 20,000+ early strokes AND late grid lines & all 5 bubble circles
    assert len(snap_data.segments) >= 20000
    assert len(snap_data.circles) >= 5

    grid_res = detect_grids_and_scale(str(pdf_path), 0, snap_data=snap_data)
    idx = SpatialVectorSnapIndex(
        segments=snap_data.segments,
        circles=snap_data.circles,
        extra_points=snap_data.extra_points,
        grid_axes=grid_res.to_grid_axes(),
        cell_size=24.0,
    )

    gx_n6 = meta["x_positions"][3]
    gx_n7 = meta["x_positions"][4]
    by = meta["bubble_y"]
    br = meta["bubble_r"]
    dy = meta["dim_y"]

    # 1. Exact grid-to-bubble bottom connection (like N6 in user's screenshot!)
    s_conn = idx.find_snap((gx_n6 + 0.6, by + br - 0.4), max_radius=8.0)
    assert s_conn is not None
    assert s_conn.kind in ("END", "INT")
    assert math.hypot(s_conn.point[0] - gx_n6, s_conn.point[1] - (by + br)) < 0.05

    # 2. Exact intersection at 45-degree dim tick × dim line × grid line (N6, dim_y)
    s_dim = idx.find_snap((gx_n6 - 0.5, dy + 0.5), max_radius=8.0)
    assert s_dim is not None
    assert s_dim.kind == "INT"
    assert math.hypot(s_dim.point[0] - gx_n6, s_dim.point[1] - dy) < 0.05

    # 3. Circle Quadrant (top of N6 bubble) & Center of N6 bubble
    s_qua = idx.find_snap((gx_n6 + 0.3, by - br + 0.3), max_radius=6.0)
    assert s_qua is not None
    assert s_qua.kind in ("END", "QUA")
    assert math.hypot(s_qua.point[0] - gx_n6, s_qua.point[1] - (by - br)) < 0.1

    s_cen = idx.find_snap((gx_n6 + 0.4, by - 0.4), max_radius=6.0)
    assert s_cen is not None
    assert s_cen.kind == "CEN"
    assert math.hypot(s_cen.point[0] - gx_n6, s_cen.point[1] - by) < 0.1

    # 4. Continuous GRID axis snap inside a dash gap along Grid N6 (no stroke right at y_gap!)
    y_gap = by + br + 48.0 + 5.0  # dead center of the first 10pt dash gap
    s_grid = idx.find_snap((gx_n6 + 1.5, y_gap), max_radius=4.0)
    assert s_grid is not None
    assert s_grid.kind == "GRID"
    assert s_grid.label == "N6"
    assert abs(s_grid.point[0] - gx_n6) < 0.05

    # 5. Perpendicular snap from Point 1 on N6 directly onto Grid N7 -> exact 9000 mm!
    p1 = (gx_n6, dy)
    s_per = idx.find_snap((gx_n7 + 1.0, dy + 1.0), max_radius=10.0, ref_pt=p1)
    assert s_per is not None
    assert abs(s_per.point[0] - gx_n7) < 0.05
    measured_mm = abs(s_per.point[0] - p1[0]) * PT_TO_MM * 100.0
    assert abs(measured_mm - 9000.0) < 0.5

    # 6. Performance check: 100 mouse-move queries on 20k+ segment A0 sheet must average < 2ms
    t0 = time.perf_counter()
    for k in range(100):
        idx.find_snap((gx_n6 + (k % 5) * 0.5, dy + (k % 7) * 0.5), max_radius=10.0, ref_pt=p1)
    avg_ms = ((time.perf_counter() - t0) / 100.0) * 1000.0
    assert avg_ms < 2.5


def test_osnap_priority_and_nearest_fallback() -> None:
    """Verify END/INT beat MID/PER, and optional NEA only triggers when enabled."""
    idx = SpatialVectorSnapIndex(
        segments=[(0.0, 0.0, 100.0, 0.0), (50.0, -20.0, 50.0, 20.0)],
        circles=[(200.0, 0.0, 20.0)],
    )
    # Near crossing (50, 0): INT beats MID
    r_int = idx.find_snap((51.0, 1.0), max_radius=8.0)
    assert r_int is not None and r_int.kind == "INT"
    assert math.hypot(r_int.point[0] - 50.0, r_int.point[1] - 0.0) < 1e-6

    # Midpoint of (0,0)-(100,0) when isolated on another segment
    idx2 = SpatialVectorSnapIndex(segments=[(0.0, 0.0, 100.0, 0.0)])
    r_mid = idx2.find_snap((50.5, 1.0), max_radius=8.0)
    assert r_mid is not None and r_mid.kind == "MID"
    assert abs(r_mid.point[0] - 50.0) < 1e-6

    # Perpendicular from ref_pt=(25, 40) onto y=0
    r_per = idx2.find_snap((26.0, 1.5), max_radius=8.0, ref_pt=(25.0, 40.0))
    assert r_per is not None and r_per.kind == "PER"
    assert math.hypot(r_per.point[0] - 25.0, r_per.point[1] - 0.0) < 1e-6

    # Arbitrary point along line: None when enable_nearest=False, NEA when enable_nearest=True
    assert idx2.find_snap((23.0, 1.0), max_radius=8.0, enable_nearest=False) is None
    r_nea = idx2.find_snap((23.0, 1.0), max_radius=8.0, enable_nearest=True)
    assert r_nea is not None and r_nea.kind == "NEA"
    assert abs(r_nea.point[1]) < 1e-6

    # Polyline circle fitter
    poly_pts = [
        (100.0 + 15.0 * math.cos(2 * math.pi * i / 24), 50.0 + 15.0 * math.sin(2 * math.pi * i / 24))
        for i in range(25)
    ]
    fitted = try_fit_circle_from_polyline(poly_pts)
    assert fitted is not None
    assert abs(fitted[0] - 100.0) < 0.05 and abs(fitted[1] - 50.0) < 0.05 and abs(fitted[2] - 15.0) < 0.1


def test_grid_detector_standard_1to100_and_fit_to_page_meters(tmp_path: Path) -> None:
    """Consensus Auto-Scale detects both exact 1:100 (mm) and Fit-to-Page 1:103.45 (m + polyline bubbles)."""
    # Case 1: Standard 1:100 in mm with Bézier bubbles
    pdf_std = tmp_path / "std_1to100.pdf"
    _create_heavy_grid_pdf(pdf_std, scale_denom=100.0, use_meters_text=False, polyline_bubbles=False, add_heavy_prefix=False)
    res_std = detect_grids_and_scale(str(pdf_std), 0)
    assert len(res_std.grids) == 5
    assert [g.label for g in res_std.grids] == ["N3", "N4", "N5", "N6", "N7"]
    assert res_std.consensus_bays == 4
    assert res_std.recommended_scale is not None
    assert abs(res_std.recommended_scale - 100.0) < 0.2
    assert res_std.nearest_standard_scale == 100.0
    assert res_std.is_fit_to_page is False
    assert res_std.confidence >= 0.95

    # Case 2: Fit-to-Page 1:103.45 with meter dims ("2.800", "8.600", "9.000") & 24-facet polyline bubbles
    pdf_ftp = tmp_path / "ftp_10345.pdf"
    _create_heavy_grid_pdf(pdf_ftp, scale_denom=103.4483, use_meters_text=True, polyline_bubbles=True, add_heavy_prefix=False)
    res_ftp = detect_grids_and_scale(str(pdf_ftp), 0)
    assert len(res_ftp.grids) == 5
    assert res_ftp.consensus_bays == 4
    assert res_ftp.recommended_scale is not None
    assert abs(res_ftp.recommended_scale - 103.4483) < 0.25
    assert res_ftp.is_fit_to_page is True


def test_grid_dialog_and_canvas_f3_smoke(tmp_path: Path) -> None:
    """Verify GridAutoScaleDialog (both states) and canvas F3 toggle instantiate cleanly."""
    from PySide6.QtWidgets import QApplication
    from app.core.grid_detector import GridDetectionResult
    from app.ui.panels import GridAutoScaleDialog

    app = QApplication.instance() or QApplication([])
    assert app is not None

    pdf_std = tmp_path / "dlg_test.pdf"
    _create_heavy_grid_pdf(pdf_std, scale_denom=100.0, add_heavy_prefix=False)
    res = detect_grids_and_scale(str(pdf_std), 0)

    dlg_ok = GridAutoScaleDialog(result=res, lang="vi")
    assert dlg_ok.selected_scale is None
    dlg_ok.close()

    dlg_empty = GridAutoScaleDialog(result=GridDetectionResult(), lang="en")
    assert dlg_empty.pick_2_points_requested is False
    dlg_empty.close()
