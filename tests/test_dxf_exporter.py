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
