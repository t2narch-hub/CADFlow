"""Batch and single-document export orchestrator."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from app.core.dxf_exporter import export_pages_to_dxf
from app.core.hatch_cleaner import clean_pdf_pages
from app.models import ExportOptions, ExportPageReport, HatchSettings, PageConfig

ProgressCallback = Callable[[int, int, str], None]


def run_export_batch(
    selected_pages: Sequence[PageConfig],
    options: ExportOptions,
    progress_cb: Optional[ProgressCallback] = None,
) -> List[ExportPageReport]:
    """Export all selected pages grouped by source PDF into Clean PDF and/or 1:1 DXF.

    Pure Python (no Qt dependency) so it can be tested headless or run inside a QThread.
    """
    grouped: Dict[str, List[PageConfig]] = defaultdict(list)
    for pc in selected_pages:
        if pc.selected:
            grouped[pc.pdf_path].append(pc)

    reports: List[ExportPageReport] = []
    total_files = len(grouped)

    for idx, (src_pdf, pages) in enumerate(grouped.items(), start=1):
        pages.sort(key=lambda p: p.page_index)
        src_path = Path(src_pdf)
        out_dir = Path(options.output_dir) if options.output_dir else src_path.parent
        out_dir.mkdir(parents=True, exist_ok=True)

        if progress_cb:
            progress_cb(idx - 1, total_files, src_path.name)

        report = ExportPageReport(source_pdf=src_pdf)

        try:
            # 1. Clean Vector PDF (exact original sheet size & multi-page structure)
            if options.export_clean_pdf:
                clean_pdf_path = str(out_dir / f"{src_path.stem}_clean.pdf")
                settings_map: Dict[int, HatchSettings] = {
                    p.page_index: p.hatch for p in pages
                }
                page_indices = [p.page_index for p in pages]
                stats = clean_pdf_pages(
                    source_pdf=src_pdf,
                    output_pdf=clean_pdf_path,
                    page_settings_map=settings_map,
                    selected_page_indices=page_indices,
                )
                report.clean_pdf_path = clean_pdf_path
                report.hatches_removed += stats.hatches_removed + stats.shadings_removed
                report.raster_images_removed += stats.rasters_removed

            # 2. 1:1 Metric CAD (.DXF R2018)
            if options.export_dxf:
                dxf_paths, dxf_hatches, scan_skipped = export_pages_to_dxf(
                    source_pdf=src_pdf,
                    page_configs=pages,
                    options=options,
                    output_dir=str(out_dir),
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
        except Exception as exc:
            report.error = str(exc)

        reports.append(report)
        if progress_cb:
            progress_cb(idx, total_files, src_path.name)

    return reports
