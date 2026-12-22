"""Automated tests for 1:1 Metric AutoCAD (.DXF R2018) exporter and batch runner."""

from __future__ import annotations

import math
from pathlib import Path

import ezdxf
import pytest

from app.core.batch_runner import run_export_batch
from app.core.dxf_exporter import export_pages_to_dxf
from app.core.pdf_analyzer import analyze_pdf
from app.models import ExportOptions
from tests.generate_sample_pdfs import generate_construction_sample_pdf


@pytest.fixture()
def sample_pdf(tmp_path: Path) -> str:
    return generate_construction_sample_pdf(str(tmp_path / "A-101_sample.pdf"))


def _measure_lwpolyline_bbox(entity):
    pts = list(entity.get_points("xy"))
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (max(xs) - min(xs), max(ys) - min(ys))


def test_dxf_exact_1to1_scaling_mm_and_ocg_layers(sample_pdf: str, tmp_path: Path) -> None:
    pages = analyze_pdf(sample_pdf)
    p1 = pages[0]
    p1.scale.scale_denominator = 100.0
    p1.scale.unit = "mm"

    opts = ExportOptions(
        export_clean_pdf=False,
        export_dxf=True,
        dxf_layer_mode="ocg",
        dxf_multi_page_mode="split",
    )
    dxf_paths, hatches_skipped, scan_skipped = export_pages_to_dxf(
        sample_pdf, [p1], opts, str(tmp_path)
    )
    assert len(dxf_paths) == 1
    assert hatches_skipped >= 3  # room + wall + column (+ white wipeout)
    assert scan_skipped == []

    doc = ezdxf.readfile(dxf_paths[0])
    auditor = doc.audit()
    assert len(auditor.errors) == 0
    assert doc.header["$INSUNITS"] == 4  # Millimeters
    assert doc.header["$MEASUREMENT"] == 1  # Metric
    assert doc.header["$DIMLFAC"] == 1.0  # Exact 1:1 AutoCAD dim measurement (never 100x!)
    assert doc.header["$DIMSTYLE"] == "Standard"
    assert doc.dimstyles.get("Standard").dxf.dimlfac == 1.0

    msp = doc.modelspace()

    # Verify OCG layers exist
    layer_names = {layer.dxf.name for layer in doc.layers}
    assert "A-WALL" in layer_names
    assert "S-GRID" in layer_names

    # Verify wall outline (60.0 mm * 100 = 6000.0 mm x 300.0 mm) preserved on A-WALL
    wall_polys = [e for e in msp.query("LWPOLYLINE") if e.dxf.layer == "A-WALL"]
    sizes = [_measure_lwpolyline_bbox(e) for e in wall_polys]
    assert any(abs(w - 6000.0) < 0.2 and abs(h - 300.0) < 0.2 for w, h in sizes)

    # Verify 3 connected line segments on S-GRID were joined into a single 4-vertex LWPOLYLINE
    grid_polys = [e for e in msp.query("LWPOLYLINE") if e.dxf.layer == "S-GRID"]
    assert any(len(list(e.get_points("xy"))) == 4 for e in grid_polys)

    # Verify circle grid bubble was detected as native CIRCLE (radius 5.0mm * 100 = 500mm)
    circles = list(msp.query("CIRCLE"))
    assert len(circles) >= 1
    assert any(abs(c.dxf.radius - 500.0) < 2.0 for c in circles)

    # Verify small dim arrowhead kept as HATCH, while white wipeout & big hatches skipped
    hatches = list(msp.query("HATCH"))
    assert len(hatches) == 1

    # Verify editable MTEXT preserved
    mtexts = [e.text for e in msp.query("MTEXT")]
    assert any("6000" in t for t in mtexts)


def test_dxf_2pt_calibrated_fit_to_page_and_meters_unit(
    sample_pdf: str, tmp_path: Path
) -> None:
    pages = analyze_pdf(sample_pdf)
    p2 = pages[1]  # rotated A3 with 58.0 mm wall representing 6000 mm
    p2.scale.scale_denominator = 6000.0 / 58.0  # 103.44827586...
    p2.scale.unit = "m"
    p2.scale.calibrated_by_2pt = True

    opts = ExportOptions(export_clean_pdf=False, export_dxf=True, dxf_layer_mode="color")
    dxf_paths, _, _ = export_pages_to_dxf(sample_pdf, [p2], opts, str(tmp_path))
    assert len(dxf_paths) == 1

    doc = ezdxf.readfile(dxf_paths[0])
    assert doc.header["$INSUNITS"] == 6  # Meters
    polys = list(doc.modelspace().query("LWPOLYLINE"))
    assert len(polys) >= 1
    # Because Page 2 is rotated 90°, the 58mm wall runs vertically -> height ~ 6.000 m!
    dims = [_measure_lwpolyline_bbox(e) for e in polys]
    assert any(
        (abs(w - 6.0) < 0.005 or abs(h - 6.0) < 0.005) for w, h in dims
    )


def test_batch_combined_dxf_and_scan_skipping(sample_pdf: str, tmp_path: Path) -> None:
    pages = analyze_pdf(sample_pdf)
    for p in pages:
        p.selected = True  # include even the scan page to verify warning + graceful skip

    out_dir = tmp_path / "out"
    opts = ExportOptions(
        export_clean_pdf=True,
        export_dxf=True,
        dxf_multi_page_mode="combined",
        output_dir=str(out_dir),
    )
    reports = run_export_batch(pages, opts)
    assert len(reports) == 1
    rep = reports[0]
    assert rep.error is None
    assert rep.clean_pdf_path is not None and Path(rep.clean_pdf_path).exists()
    assert len(rep.dxf_paths) == 1 and rep.dxf_paths[0].endswith("_combined_1to1.dxf")
    assert rep.scan_pages_skipped == [3]
    assert len(rep.warnings) == 1

    doc = ezdxf.readfile(rep.dxf_paths[0])
    assert len(doc.audit().errors) == 0


def test_dxf_truetype_font_mapping_and_width_calibration() -> None:
    from app.core.dxf_exporter import (
        _compute_span_width_factor,
        _escape_mtext,
        _resolve_ttf_font_spec,
    )

    # Subset prefix stripping + Bold/Italic/Family mapping to guaranteed Windows core TTFs
    s_reg = _resolve_ttf_font_spec("ABCDEE+ArialMT", flags=0)
    assert s_reg.style_name == "Standard"
    assert s_reg.ttf_file == "arial.ttf"
    assert s_reg.family == "Arial"

    s_bold = _resolve_ttf_font_spec("XYZABC+Helvetica-Bold", flags=16)
    assert s_bold.style_name == "CADFLOW_ARIAL_B"
    assert s_bold.ttf_file == "arialbd.ttf"
    assert s_bold.bold is True

    s_narrow = _resolve_ttf_font_spec("ABCDEF+ArialNarrow-Bold", flags=16)
    assert s_narrow.ttf_file == "arialbd.ttf"
    assert s_narrow.is_condensed_hint is True

    s_calibri = _resolve_ttf_font_spec("BCDEFG+Calibri-Italic", flags=2)
    assert s_calibri.family == "Calibri"
    assert s_calibri.ttf_file == "calibrii.ttf"

    s_serif = _resolve_ttf_font_spec("TimesNewRomanPS-BoldMT", flags=20)
    assert s_serif.family == "Times New Roman"
    assert s_serif.ttf_file == "timesbd.ttf"

    s_mono = _resolve_ttf_font_spec("CourierNewPSMT", flags=8)
    assert s_mono.family == "Consolas"
    assert s_mono.ttf_file == "consola.ttf"

    # Exact width factor calibration: "MECHANICAL" in 12pt Arial Regular is ~78.67 pt wide
    wf_normal = _compute_span_width_factor(
        "MECHANICAL", (0.0, 0.0, 78.67, 14.0), (1.0, 0.0), 12.0, s_reg
    )
    assert abs(wf_normal - 1.0) < 0.02

    # Condensed span (~75% of Arial Regular width) should calibrate to ~0.75
    wf_cond = _compute_span_width_factor(
        "MECHANICAL", (0.0, 0.0, 59.0, 14.0), (1.0, 0.0), 12.0, s_reg
    )
    assert 0.72 <= wf_cond <= 0.78

    # Vertical text (90 deg) uses bbox height
    wf_vert = _compute_span_width_factor(
        "MECHANICAL", (0.0, 0.0, 14.0, 59.0), (0.0, -1.0), 12.0, s_reg
    )
    assert 0.72 <= wf_vert <= 0.78

    # MTEXT control characters escaped safely
    assert _escape_mtext(r"A\B {C}") == r"A\\B \{C\}"


def test_dxf_export_truetype_styles_escaped_text_and_unicode(tmp_path: Path) -> None:
    import pymupdf as fitz

    pdf_path = tmp_path / "fonts_test.pdf"
    pdf = fitz.open()
    page = pdf.new_page(width=595, height=420)
    # Normal + Bold + Condensed (via horizontal scaling matrix) + special braces + Serif
    page.insert_text((40, 80), "MECHANICAL", fontsize=12, fontname="helv")
    page.insert_text((40, 110), "LOUVRE FACED {SUPPLY\\AIR}", fontsize=10, fontname="hebo")
    page.insert_text((40, 140), "TIMES SERIF NOTE", fontsize=10, fontname="tiro")
    page.insert_text((40, 170), "MONO CODE 1234", fontsize=10, fontname="cour")
    # Condensed text via horizontal 0.75x morph around pivot
    pivot = fitz.Point(40, 210)
    page.insert_text(
        pivot,
        "SWIVELLING LONG-THROW AIR JET NOZZLE",
        fontsize=10,
        fontname="helv",
        morph=(pivot, fitz.Matrix(0.75, 1.0)),
    )
    pdf.save(str(pdf_path))
    pdf.close()

    pages = analyze_pdf(str(pdf_path))
    pages[0].scale.scale_denominator = 100.0
    pages[0].scale.unit = "mm"

    opts = ExportOptions(export_clean_pdf=False, export_dxf=True)
    dxf_paths, _, _ = export_pages_to_dxf(str(pdf_path), [pages[0]], opts, str(tmp_path))
    assert len(dxf_paths) == 1

    doc = ezdxf.readfile(dxf_paths[0])
    assert len(doc.audit().errors) == 0

    # Standard style must be Arial TrueType (never blocky txt.shx!)
    std = doc.styles.get("Standard")
    assert std.dxf.font.lower() == "arial.ttf"
    assert std.get_extended_font_data() == ("Arial", False, False)

    # Bold / Times / Consolas TrueType styles created with proper Windows extended font data
    assert "CADFLOW_ARIAL_B" in doc.styles
    assert doc.styles.get("CADFLOW_ARIAL_B").get_extended_font_data() == ("Arial", False, True)
    assert "CADFLOW_TIMES" in doc.styles
    assert doc.styles.get("CADFLOW_TIMES").get_extended_font_data() == ("Times New Roman", False, False)
    assert "CADFLOW_CONSOLAS" in doc.styles
    assert doc.styles.get("CADFLOW_CONSOLAS").get_extended_font_data() == ("Consolas", False, False)

    mtexts = list(doc.modelspace().query("MTEXT"))
    plain_map = {m.plain_text(): m for m in mtexts}
    assert "MECHANICAL" in plain_map
    assert "LOUVRE FACED {SUPPLY\\AIR}" in plain_map
    assert plain_map["LOUVRE FACED {SUPPLY\\AIR}"].dxf.style == "CADFLOW_ARIAL_B"
    assert "TIMES SERIF NOTE" in plain_map
    assert plain_map["TIMES SERIF NOTE"].dxf.style == "CADFLOW_TIMES"
    assert "MONO CODE 1234" in plain_map
    assert plain_map["MONO CODE 1234"].dxf.style == "CADFLOW_CONSOLAS"

    # Condensed 0.75x span must carry inline \W width calibration <= 0.80
    cond_m = plain_map["SWIVELLING LONG-THROW AIR JET NOZZLE"]
    assert "\\W0.7" in cond_m.text or "\\W0.80;" in cond_m.text


def test_dxf_absolute_exact_9000mm_calibration_precision(tmp_path: Path) -> None:
    """Reproduce Revit 8999.999mm drift from PDF point truncation and verify exact 9000.000000mm."""
    import pymupdf as fitz
    from PySide6.QtWidgets import QApplication
    from app.models import PT_TO_MM
    from app.ui.panels import PickScaleDialog

    app = QApplication.instance() or QApplication([])
    assert app is not None

    # Realistic Revit/AutoCAD PDF where 90mm (=255.118110236...pt) is truncated in PDF/float32
    # At naive 1:100.0000, 255.1180725 * PT_TO_MM * 100 = 8999.99867 mm -> Revit displays 8999.999!
    from app.core.geometry_utils import SpatialVectorSnapIndex
    from app.core.pdf_analyzer import extract_page_vector_snap_data

    x1_pt = 100.0
    x2_pt = x1_pt + 255.11808

    pdf_path = tmp_path / "exact_9000.pdf"
    pdf = fitz.open()
    page = pdf.new_page(width=600, height=400)
    sh = page.new_shape()
    sh.draw_line(fitz.Point(x1_pt, 50.0), fitz.Point(x1_pt, 300.0))
    sh.finish(color=(0, 0, 0), width=0.5, closePath=False)
    sh.draw_line(fitz.Point(x2_pt, 50.0), fitz.Point(x2_pt, 300.0))
    sh.finish(color=(0, 0, 0), width=0.5, closePath=False)
    sh.commit()
    pdf.save(str(pdf_path))
    pdf.close()

    # Snap both grid endpoints via SpatialVectorSnapIndex (exact Pick 2 Points flow)
    snap_data = extract_page_vector_snap_data(str(pdf_path), 0)
    idx = SpatialVectorSnapIndex(snap_data.segments)
    s1 = idx.find_snap((x1_pt + 0.5, 50.5), max_radius=6.0)
    s2 = idx.find_snap((x2_pt - 0.5, 50.5), max_radius=6.0)
    assert s1 is not None and s2 is not None
    picked_dist_pt = math.hypot(s2.point[0] - s1.point[0], s2.point[1] - s1.point[1])

    # Calibrate via PickScaleDialog entering exact 9000.0 mm
    dlg = PickScaleDialog(
        paper_dist_mm=picked_dist_pt * PT_TO_MM,
        unit="mm",
        current_scale=100.0,
        lang="en",
        paper_dist_pt=picked_dist_pt,
    )
    dlg.spin_real.setValue(9000.0)
    dlg._on_apply()
    assert dlg.exact_pt_to_mm is not None
    assert dlg.calculated_scale is not None
    dlg.close()

    pages = analyze_pdf(str(pdf_path))
    p = pages[0]
    p.scale.scale_denominator = dlg.calculated_scale
    p.scale.exact_pt_to_mm = dlg.exact_pt_to_mm
    p.scale.unit = "mm"

    opts = ExportOptions(export_clean_pdf=False, export_dxf=True)
    dxf_paths, _, _ = export_pages_to_dxf(str(pdf_path), [p], opts, str(tmp_path))
    doc = ezdxf.readfile(dxf_paths[0])

    xs = sorted(e.dxf.start.x for e in doc.modelspace().query("LINE"))
    assert len(xs) == 2
    dxf_dist_mm = xs[1] - xs[0]
    # Must be exact to sub-nanometer (< 1e-6 mm), so Revit displays exact 9000.000!
    assert abs(dxf_dist_mm - 9000.0) < 1e-6
    revit_feet_roundtrip_mm = (dxf_dist_mm / 304.8) * 304.8
    assert f"{revit_feet_roundtrip_mm:.3f}" == "9000.000"


