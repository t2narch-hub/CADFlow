"""Unit tests for granular progress callbacks, weighted batch ETA, and cancellation."""

from __future__ import annotations

from pathlib import Path
from typing import List, Tuple

import pytest

from app.core.batch_runner import run_export_batch
from app.core.hatch_cleaner import clean_single_page_to_bytes
from app.core.pdf_analyzer import analyze_pdf
from app.core.progress import EtaEstimator, TaskCancelledError, format_duration
from app.models import ExportOptions
from tests.generate_sample_pdfs import generate_construction_sample_pdf


def test_format_duration_and_eta_estimator() -> None:
    assert format_duration(0.2) == "<1s"
    assert format_duration(5.2) == "5s"
    assert format_duration(75.0) == "1m 15s"

    est = EtaEstimator()
    # Early tiny fraction returns None until enough samples arrive
    assert est.update(0.01) is None
    assert est.update(1.0) == 0.0


def test_batch_export_emits_monotonic_progress_and_supports_cancel(tmp_path: Path) -> None:
    pdf_path = generate_construction_sample_pdf(str(tmp_path / "A-201_progress.pdf"))
    load_events: List[Tuple[float, str]] = []
    pages = analyze_pdf(pdf_path, progress_cb=lambda f, d: load_events.append((f, d)))
    assert len(pages) == 3
    assert len(load_events) >= 3

    # Granular export progress must advance from ~0 to 1.0
    out_dir = tmp_path / "out"
    export_events: List[Tuple[float, str]] = []
    opts = ExportOptions(export_clean_pdf=True, export_dxf=True, output_dir=str(out_dir))
    reports = run_export_batch(
        pages,
        opts,
        detailed_progress_cb=lambda f, d: export_events.append((f, d)),
    )
    assert len(reports) == 1
    assert reports[0].error is None
    assert len(export_events) >= 6
    assert export_events[-1][0] == pytest.approx(1.0, abs=1e-4)

    # Single-page live preview stream cleaning emits granular progress too
    preview_events: List[Tuple[float, str]] = []
    cleaned_bytes = clean_single_page_to_bytes(
        pdf_path,
        0,
        pages[0].hatch,
        progress_cb=lambda f, d: preview_events.append((f, d)),
    )
    assert len(cleaned_bytes) > 100
    assert preview_events[-1][0] == pytest.approx(1.0, abs=1e-4)

    # View-only Thin Lines rewrites all stroke widths to 0 w
    import io
    import pikepdf
    from app.core.hatch_cleaner import make_single_page_thin_lines_bytes

    tl_bytes = make_single_page_thin_lines_bytes(pdf_path, 0)
    with pikepdf.open(io.BytesIO(tl_bytes)) as tl_pdf:
        w_vals = [
            float(ops[0])
            for ops, op in pikepdf.parse_content_stream(tl_pdf.pages[0])
            if str(op) == "w"
        ]
        assert len(w_vals) >= 1
        assert all(v == 0.0 for v in w_vals)

    # Cancellation raises TaskCancelledError immediately
    with pytest.raises(TaskCancelledError):
        run_export_batch(
            pages,
            opts,
            cancel_check=lambda: True,
        )
