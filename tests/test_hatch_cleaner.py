"""Automated tests for PDF analyzer and lossless pikepdf solid hatch cleaner."""

from __future__ import annotations

from pathlib import Path

import pymupdf as fitz
import pytest

from app.core.hatch_cleaner import clean_pdf_pages
from app.core.pdf_analyzer import analyze_pdf
from app.models import HatchSettings
from tests.generate_sample_pdfs import generate_construction_sample_pdf


@pytest.fixture()
def sample_pdf(tmp_path: Path) -> str:
    return generate_construction_sample_pdf(str(tmp_path / "A-101_sample.pdf"))


def test_analyzer_detects_sheets_scans_and_colors(sample_pdf: str) -> None:
    pages = analyze_pdf(sample_pdf)
    assert len(pages) == 3

    p1, p2, p3 = pages
    assert p1.sheet_name == "A1"
    assert abs(p1.width_mm - 841.0) < 0.5
    assert abs(p1.height_mm - 594.0) < 0.5
    assert p1.is_scan is False
    assert p1.image_count == 1
    assert len(p1.solid_fills) >= 4

    # White wipeout detected and defaults to kept (remove_enabled = False)
    white_groups = [g for g in p1.color_groups if g.is_white]
    assert len(white_groups) == 1
    assert white_groups[0].remove_enabled is False
    assert "#ffffff" in p1.hatch.kept_color_hexes

    # Page 2 is rotated A3
    assert p2.sheet_name == "A3"
    assert p2.rotation == 90
    assert p2.is_scan is False

    # Page 3 is detected as raster scan
    assert p3.sheet_name == "A3"
    assert p3.is_scan is True
    assert p3.selected is False


def test_clean_pdf_preserves_sheet_size_outlines_arrows_and_wipeouts(
    sample_pdf: str, tmp_path: Path
) -> None:
    pages = analyze_pdf(sample_pdf)
    p1, p2 = pages[0], pages[1]

    out_pdf = str(tmp_path / "A-101_clean.pdf")
    stats = clean_pdf_pages(
        source_pdf=sample_pdf,
        output_pdf=out_pdf,
        page_settings_map={0: p1.hatch, 1: p2.hatch},
        selected_page_indices=[0, 1],
    )
    assert stats.hatches_removed >= 4  # room + wall + column on p1 + wall on p2
    assert stats.outlines_preserved >= 3  # wall + col on p1 + wall on p2

    # Verify exact sheet dimensions & rotation preserved
    orig = fitz.open(sample_pdf)
    cleaned = fitz.open(out_pdf)
    try:
        assert len(cleaned) == 2
        assert abs(cleaned[0].rect.width - orig[0].rect.width) < 1e-3
        assert abs(cleaned[0].rect.height - orig[0].rect.height) < 1e-3
        assert cleaned[1].rotation == 90
        assert abs(cleaned[1].rect.width - orig[1].rect.width) < 1e-3

        # Inspect remaining drawings on cleaned Page 1
        drawings = cleaned[0].get_drawings()
        remaining_fills = [d for d in drawings if d.get("fill") is not None]
        remaining_strokes = [d for d in drawings if d.get("color") is not None]

        # Wall & column outlines must still exist as stroked paths!
        assert len(remaining_strokes) >= 4

        # Only small dim arrowhead + white wipeout should remain filled
        assert len(remaining_fills) == 2
        has_white = any(d["fill"] == (1.0, 1.0, 1.0) for d in remaining_fills)
        has_blue_arrow = any(
            d["fill"] is not None and d["fill"][2] > 0.8 and d["fill"][0] < 0.3
            for d in remaining_fills
        )
        assert has_white is True
        assert has_blue_arrow is True

        # Embedded raster logo must be preserved by default
        assert len(cleaned[0].get_images()) == 1
    finally:
        orig.close()
        cleaned.close()


def test_clean_pdf_zero_guard_removes_arrowhead_and_raster_toggle(
    sample_pdf: str, tmp_path: Path
) -> None:
    pages = analyze_pdf(sample_pdf)
    settings = pages[0].hatch.clone()
    settings.min_area_mm2 = 0.0  # disable small detail guard
    settings.remove_raster_images = True
    settings.kept_color_hexes.clear()  # also remove white wipeout

    out_pdf = str(tmp_path / "A-101_strip_all.pdf")
    stats = clean_pdf_pages(
        source_pdf=sample_pdf,
        output_pdf=out_pdf,
        page_settings_map={0: settings},
        selected_page_indices=[0],
    )
    assert stats.rasters_removed == 1

    cleaned = fitz.open(out_pdf)
    try:
        drawings = cleaned[0].get_drawings()
        remaining_fills = [d for d in drawings if d.get("fill") is not None]
        assert len(remaining_fills) == 0
        assert len(cleaned[0].get_images()) == 0
    finally:
        cleaned.close()
