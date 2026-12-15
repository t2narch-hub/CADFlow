"""Batch and single-document export orchestrator with weighted granular progress & cancellation."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from app.core.dxf_exporter import export_pages_to_dxf
from app.core.hatch_cleaner import clean_pdf_pages
from app.core.progress import CancelCheck, SubProgressCallback, TaskCancelledError
from app.models import ExportOptions, ExportPageReport, HatchSettings, PageConfig

ProgressCallback = Callable[[int, int, str], None]


def run_export_batch(
    selected_pages: Sequence[PageConfig],
    options: ExportOptions,
    progress_cb: Optional[ProgressCallback] = None,
    detailed_progress_cb: Optional[SubProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
) -> List[ExportPageReport]:
    """Export all selected pages grouped by source PDF into Clean PDF and/or 1:1 DXF.

    Pure Python (no Qt dependency) so it can be tested headless or run inside a QThread.
    Emits vector-count-weighted granular progress in [0.0, 1.0] via `detailed_progress_cb`
    so real-time ETA stays accurate even when mixing heavy A0 sheets with light A3 sheets.
    """
    grouped: Dict[str, List[PageConfig]] = defaultdict(list)
    for pc in selected_pages:
        if pc.selected:
            grouped[pc.pdf_path].append(pc)

    reports: List[ExportPageReport] = []
    items = list(grouped.items())
    total_files = len(items)
    if total_files == 0:
        if detailed_progress_cb:
            detailed_progress_cb(1.0, "Nothing to export")
        return reports

    # Compute weighted work units per file based on page vector counts
    pdf_ratio = 0.35 if (options.export_clean_pdf and options.export_dxf) else (1.0 if options.export_clean_pdf else 0.0)
    dxf_ratio = 0.65 if (options.export_clean_pdf and options.export_dxf) else (1.0 if options.export_dxf else 0.0)

    file_weights = [
        float(sum(max(p.vector_count, 300) for p in pages))
        for _, pages in items
    ]
    total_weight = sum(file_weights) or 1.0
    done_weight = 0.0

    for idx, ((src_pdf, pages), fw) in enumerate(zip(items, file_weights), start=1):
        if cancel_check and cancel_check():
            raise TaskCancelledError()

        pages.sort(key=lambda p: p.page_index)
        src_path = Path(src_pdf)
        out_dir = Path(options.output_dir) if options.output_dir else src_path.parent
        out_dir.mkdir(parents=True, exist_ok=True)

        f_base = done_weight / total_weight
        f_span = fw / total_weight

        if progress_cb:
            progress_cb(idx - 1, total_files, src_path.name)
        if detailed_progress_cb:
            detailed_progress_cb(f_base, f"File {idx}/{total_files} · {src_path.name}")

        report = ExportPageReport(source_pdf=src_pdf)

        try:
            # 1. Clean Vector PDF (exact original sheet size & multi-page structure)
            if options.export_clean_pdf:
                clean_pdf_path = str(out_dir / f"{src_path.stem}_clean.pdf")
                settings_map: Dict[int, HatchSettings] = {
                    p.page_index: p.hatch for p in pages
                }
                page_indices = [p.page_index for p in pages]
                seg_base = f_base
                seg_span = f_span * pdf_ratio

                def _clean_cb(f: float, detail: str, b: float = seg_base, s: float = seg_span, fname: str = src_path.name) -> None:
                    if detailed_progress_cb:
                        detailed_progress_cb(b + s * f, f"Clean PDF · {fname} — {detail}")

                stats = clean_pdf_pages(
                    source_pdf=src_pdf,
                    output_pdf=clean_pdf_path,
                    page_settings_map=settings_map,
                    selected_page_indices=page_indices,
                    progress_cb=_clean_cb if detailed_progress_cb else None,
                    cancel_check=cancel_check,
                )
                report.clean_pdf_path = clean_pdf_path
                report.hatches_removed += stats.hatches_removed + stats.shadings_removed
                report.raster_images_removed += stats.rasters_removed

            # 2. 1:1 Metric CAD (.DXF R2018)
            if options.export_dxf:
                seg_base = f_base + f_span * pdf_ratio
                seg_span = f_span * dxf_ratio

                def _dxf_cb(f: float, detail: str, b: float = seg_base, s: float = seg_span, fname: str = src_path.name) -> None:
                    if detailed_progress_cb:
                        detailed_progress_cb(b + s * f, f"DXF 1:1 · {fname} — {detail}")

                dxf_paths, dxf_hatches, scan_skipped = export_pages_to_dxf(
                    source_pdf=src_pdf,
                    page_configs=pages,
                    options=options,
                    output_dir=str(out_dir),
                    progress_cb=_dxf_cb if detailed_progress_cb else None,
                    cancel_check=cancel_check,
                )
                report.dxf_paths.extend(dxf_paths)
                report.scan_pages_skipped.extend(scan_skipped)
                if not options.export_clean_pdf:
                    report.hatches_removed += dxf_hatches
                if scan_skipped:
                    pages_str = ", ".join(f"P{n}" for n in scan_skipped)
                    report.warnings.append(
                        f"Skipped scan page(s) for DXF export: {pages_str}"
                    )
        except TaskCancelledError:
            raise
        except Exception as exc:
            report.error = str(exc)

        reports.append(report)
        done_weight += fw
        if progress_cb:
            progress_cb(idx, total_files, src_path.name)
        if detailed_progress_cb:
            detailed_progress_cb(done_weight / total_weight, f"Completed {src_path.name}")

    return reports
