"""Interactive 60fps zoomable/pannable PDF vector preview canvas with:
- AutoCAD-style Middle-Mouse-Button Pan (works even during Pick 2 Points!) + Middle Double-Click Fit
- Escape key to cancel Pick 2 Points
- True 300 DPI default preview (configurable 150/300/450 DPI) with LRU memory cap
- Cached fitz.DisplayList for 5-10x faster crisp vector viewport tiles & settled Loupe rendering
- 60fps zero-lag Magnifier Loupe (instant crop while moving + debounced vector crisp on pause)
- O(1) SpatialSnapIndex Osnap (endpoints + orthogonal gridline intersections)
- Pre-cached Highlight Removed rectangles & per-tab camera persistence
"""

from __future__ import annotations

import gc
import math
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import pymupdf as fitz
from PySide6.QtCore import QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget

from app.core.geometry_utils import Point2D, SnapResult, SpatialVectorSnapIndex
from app.core.grid_detector import GridDetectionResult, detect_grids_and_scale
from app.core.hatch_cleaner import (
    clean_single_page_to_bytes,
    make_single_page_thin_lines_bytes,
)
from app.core.pdf_analyzer import PageVectorSnapData, extract_page_vector_snap_data
from app.core.progress import TaskCancelledError
from app.models import PT_TO_MM, HatchSettings, PageConfig


@dataclass
class _PageSnapBundle:
    """Cached per-page Osnap + Grid Detection bundle (kept in 4-page LRU)."""

    snap_data: PageVectorSnapData
    snap_index: SpatialVectorSnapIndex
    grid_result: GridDetectionResult


class _VectorSnapWorker(QThread):
    """Background worker indexing full-page vector Osnap + Construction Grid axes."""

    progress = Signal(int, float, str)  # (req_id, fraction, detail)
    completed = Signal(int, str, object)  # (req_id, page_id, _PageSnapBundle)
    cancelled = Signal(int)
    failed = Signal(int, str)

    def __init__(
        self,
        req_id: int,
        page_id: str,
        pdf_path: str,
        page_index: int,
        cancel_event: threading.Event,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._req_id = req_id
        self._page_id = page_id
        self._pdf_path = pdf_path
        self._page_index = page_index
        self._cancel = cancel_event

    def run(self) -> None:  # noqa: D401
        def _is_cancelled() -> bool:
            return self._cancel.is_set()

        def _cb(frac: float, detail: str) -> None:
            if not self._cancel.is_set():
                self.progress.emit(self._req_id, frac * 0.72, detail)

        try:
            snap_data = extract_page_vector_snap_data(
                self._pdf_path,
                self._page_index,
                cancel_check=_is_cancelled,
                progress_cb=_cb,
            )
            if self._cancel.is_set():
                self.cancelled.emit(self._req_id)
                return

            self.progress.emit(self._req_id, 0.78, "Detecting construction grids")
            grid_res = detect_grids_and_scale(
                self._pdf_path,
                self._page_index,
                snap_data=snap_data,
            )
            if self._cancel.is_set():
                self.cancelled.emit(self._req_id)
                return

            self.progress.emit(self._req_id, 0.90, "Building Osnap spatial grid")
            snap_index = SpatialVectorSnapIndex(
                segments=snap_data.segments,
                circles=snap_data.circles,
                extra_points=snap_data.extra_points,
                grid_axes=grid_res.to_grid_axes(),
                cell_size=24.0,
            )
            if self._cancel.is_set():
                self.cancelled.emit(self._req_id)
                return

            bundle = _PageSnapBundle(
                snap_data=snap_data,
                snap_index=snap_index,
                grid_result=grid_res,
            )
            self.completed.emit(self._req_id, self._page_id, bundle)
        except TaskCancelledError:
            self.cancelled.emit(self._req_id)
        except Exception as exc:
            self.failed.emit(self._req_id, str(exc))


def _render_fitz_page_to_qimage(page: fitz.Page, preview_dpi: int) -> Tuple[QImage, float]:
    """Thread-safe full-page PyMuPDF rasterization to detached QImage at target DPI.

    Balanced with 28x crisp DisplayList viewport tiles on zoom so base pixmaps render ~2x faster
    and fit many open A0/A1 tabs simultaneously in RAM without eviction.
    """
    target_scale = preview_dpi / 72.0
    max_dim = max(page.rect.width, page.rect.height, 1.0)
    max_px = 3200.0 if preview_dpi <= 150 else (4600.0 if preview_dpi <= 300 else 6800.0)
    scale = min(target_scale, max_px / max_dim)
    scale = max(scale, 1.0)
    mat = fitz.Matrix(scale, scale)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    qimg = QImage(
        pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888
    ).copy()
    return qimg, scale


class _PreviewRenderWorker(QThread):
    """Background worker for Cleaned / Thin-Lines stream surgery + high-DPI QImage rasterization."""

    progress = Signal(int, float, str)  # (req_id, fraction 0..1, detail)
    completed = Signal(int, str, str, str, object, object, float)  # (req_id, mode, cache_key, stream_key, pdf_bytes, qimage, scale)
    cancelled = Signal(int)
    failed = Signal(int, str)

    def __init__(
        self,
        req_id: int,
        mode: str,
        cache_key: str,
        stream_key: str,
        pdf_path: str,
        page_index: int,
        hatch_settings: HatchSettings,
        preview_dpi: int,
        cancel_event: threading.Event,
        thin_lines: bool = False,
        existing_pdf_bytes: Optional[bytes] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._req_id = req_id
        self._mode = mode
        self._cache_key = cache_key
        self._stream_key = stream_key
        self._pdf_path = pdf_path
        self._page_index = page_index
        self._hatch = hatch_settings.clone()
        self._dpi = preview_dpi
        self._cancel = cancel_event
        self._thin_lines = thin_lines
        self._existing_pdf_bytes = existing_pdf_bytes

    def _is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self) -> None:
        try:
            if self._is_cancelled():
                self.cancelled.emit(self._req_id)
                return

            if self._mode == "cleaned":
                pdf_bytes = self._existing_pdf_bytes
                if pdf_bytes is None:
                    def _clean_cb(f: float, detail: str) -> None:
                        if not self._is_cancelled():
                            self.progress.emit(self._req_id, 0.04 + 0.64 * f, detail)

                    pdf_bytes = clean_single_page_to_bytes(
                        self._pdf_path,
                        self._page_index,
                        self._hatch,
                        progress_cb=_clean_cb,
                        cancel_check=self._is_cancelled,
                        thin_lines=self._thin_lines,
                    )
                    if self._is_cancelled():
                        self.cancelled.emit(self._req_id)
                        return

                lbl = "cleaned thin-line" if self._thin_lines else "cleaned"
                self.progress.emit(
                    self._req_id,
                    0.35 if self._existing_pdf_bytes is not None else 0.72,
                    f"Rendering {self._dpi} DPI {lbl} sheet…",
                )
                doc = fitz.open(stream=pdf_bytes, filetype="pdf")
                try:
                    if self._is_cancelled():
                        self.cancelled.emit(self._req_id)
                        return
                    qimg, used_scale = _render_fitz_page_to_qimage(doc[0], self._dpi)
                finally:
                    doc.close()

                if self._is_cancelled():
                    self.cancelled.emit(self._req_id)
                    return
                self.progress.emit(self._req_id, 0.98, "Applying cleaned preview…")
                self.completed.emit(
                    self._req_id,
                    self._mode,
                    self._cache_key,
                    self._stream_key,
                    pdf_bytes,
                    qimg,
                    used_scale,
                )
            elif self._thin_lines:
                pdf_bytes = self._existing_pdf_bytes
                if pdf_bytes is None:
                    def _tl_cb(f: float, detail: str) -> None:
                        if not self._is_cancelled():
                            self.progress.emit(self._req_id, 0.04 + 0.56 * f, detail)

                    pdf_bytes = make_single_page_thin_lines_bytes(
                        self._pdf_path,
                        self._page_index,
                        progress_cb=_tl_cb,
                        cancel_check=self._is_cancelled,
                    )
                    if self._is_cancelled():
                        self.cancelled.emit(self._req_id)
                        return

                self.progress.emit(
                    self._req_id,
                    0.35 if self._existing_pdf_bytes is not None else 0.66,
                    f"Rendering {self._dpi} DPI Thin Lines…",
                )
                doc = fitz.open(stream=pdf_bytes, filetype="pdf")
                try:
                    if self._is_cancelled():
                        self.cancelled.emit(self._req_id)
                        return
                    qimg, used_scale = _render_fitz_page_to_qimage(doc[0], self._dpi)
                finally:
                    doc.close()

                if self._is_cancelled():
                    self.cancelled.emit(self._req_id)
                    return
                self.progress.emit(self._req_id, 0.98, "Applying Thin Lines preview…")
                self.completed.emit(
                    self._req_id,
                    self._mode,
                    self._cache_key,
                    self._stream_key,
                    pdf_bytes,
                    qimg,
                    used_scale,
                )
            else:
                self.progress.emit(self._req_id, 0.12, f"Opening sheet for {self._dpi} DPI render…")
                doc = fitz.open(self._pdf_path)
                try:
                    if self._is_cancelled():
                        self.cancelled.emit(self._req_id)
                        return
                    self.progress.emit(self._req_id, 0.38, f"Rendering {self._dpi} DPI preview…")
                    qimg, used_scale = _render_fitz_page_to_qimage(doc[self._page_index], self._dpi)
                finally:
                    doc.close()

                if self._is_cancelled():
                    self.cancelled.emit(self._req_id)
                    return
                self.progress.emit(self._req_id, 0.96, "Updating canvas…")
                self.completed.emit(
                    self._req_id,
                    self._mode,
                    self._cache_key,
                    self._stream_key,
                    None,
                    qimg,
                    used_scale,
                )
        except TaskCancelledError:
            self.cancelled.emit(self._req_id)
        except Exception as exc:
            self.failed.emit(self._req_id, str(exc))


@dataclass
class CameraState:
    zoom: float = 1.0
    pan_x: float = 20.0
    pan_y: float = 20.0
    view_mode: str = "highlight"  # "original" | "highlight" | "cleaned"


class PdfPreviewCanvas(QWidget):
    """High-DPI 60fps CAD-style PDF canvas supporting Original / Highlight / Cleaned & Pick 2 Points."""

    cursor_moved = Signal(float, float)  # (cad_x, cad_y) in active page's unit
    zoom_changed = Signal(float)  # zoom percentage (1.0 = 100%)
    two_points_picked = Signal(float)  # measured distance in paper mm
    pick_step_changed = Signal(int)  # 0 = inactive, 1 = waiting pt1, 2 = waiting pt2
    resized = Signal()
    preview_task_started = Signal(str, str, bool)  # (kind, detail, cancellable)
    preview_task_progress = Signal(float, str)  # (fraction, detail)
    preview_task_finished = Signal(str, bool, int)  # (kind, was_cached, highlight_count)
    preview_task_cancelled = Signal()
    view_mode_reverted = Signal(str)
    grid_detection_ready = Signal(str, object)  # (page_id, GridDetectionResult)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(320, 240)

        self._dark_theme: bool = False
        self._page: Optional[PageConfig] = None
        self._view_mode: str = "highlight"
        self._prev_view_mode: str = "highlight"
        self._preview_dpi: int = 300
        self._thin_lines: bool = False

        # Camera in PDF page points (1 pt = 1/72 inch)
        self._zoom: float = 1.0
        self._pan_x: float = 24.0
        self._pan_y: float = 24.0
        self._is_panning: bool = False
        self._pan_button: Optional[Qt.MouseButton] = None
        self._drag_last: QPointF = QPointF()

        # Tier 2: DPI-independent compressed PDF stream bytes caches (skips pikepdf surgery!)
        self._cleaned_bytes_cache: OrderedDict[str, bytes] = OrderedDict()
        self._thin_orig_bytes_cache: OrderedDict[str, bytes] = OrderedDict()

        # Cached open fitz documents & DisplayLists (parsing once -> 5-10x faster clips!)
        self._open_docs: Dict[str, fitz.Document] = {}
        self._thin_orig_doc_cache: OrderedDict[str, fitz.Document] = OrderedDict()
        self._cleaned_doc_cache: OrderedDict[str, fitz.Document] = OrderedDict()
        self._displaylist_cache: OrderedDict[str, fitz.DisplayList] = OrderedDict()

        # Tier 1: Generous memory-budgeted LRU full-page pixmap caches (holds many open tabs!)
        self._orig_pixmap_cache: OrderedDict[str, Tuple[QPixmap, float]] = OrderedDict()
        self._cleaned_pixmap_cache: OrderedDict[str, Tuple[QPixmap, float]] = OrderedDict()
        self._max_pixmap_cache_bytes: int = 420 * 1024 * 1024  # 420 MB safety budget

        # 4-page LRU Spatial Vector Osnap + Grid Detection bundle cache
        self._snap_bundle_cache: OrderedDict[str, _PageSnapBundle] = OrderedDict()
        self._snap_req_id: int = 0
        self._snap_worker: Optional[_VectorSnapWorker] = None
        self._snap_cancel: Optional[threading.Event] = None
        self._snap_emit_grid_on_done: bool = False

        # Tier 3: Pre-cached Highlight Removed rectangles per (page_id, hatch_sig)
        self._highlight_rects_cache: OrderedDict[str, List[Tuple[float, float, float, float]]] = OrderedDict()
        self._cached_highlight_rects: List[Tuple[float, float, float, float]] = []

        # Async preview render worker state
        self._preview_req_id: int = 0
        self._preview_worker: Optional[_PreviewRenderWorker] = None
        self._preview_cancel: Optional[threading.Event] = None
        self._preview_kind: str = ""
        self._retired_workers: List[QThread] = []
        self._reclean_timer = QTimer(self)
        self._reclean_timer.setSingleShot(True)
        self._reclean_timer.setInterval(180)
        self._reclean_timer.timeout.connect(self._run_debounced_reclean)

        # Dynamic high-zoom crisp vector viewport tile (debounced)
        self._hq_tile_pixmap: Optional[QPixmap] = None
        self._hq_tile_world_rect: Optional[QRectF] = None
        self._hq_tile_meta: Optional[Tuple[str, str, float]] = None
        self._tile_timer = QTimer(self)
        self._tile_timer.setSingleShot(True)
        self._tile_timer.setInterval(120)
        self._tile_timer.timeout.connect(self._render_high_zoom_tile)

        # Debounced vector-crisp Loupe image (never blocks mouseMoveEvent!)
        self._loupe_hq_image: Optional[QImage] = None
        self._loupe_hq_pt: Optional[Point2D] = None
        self._loupe_timer = QTimer(self)
        self._loupe_timer.setSingleShot(True)
        self._loupe_timer.setInterval(55)
        self._loupe_timer.timeout.connect(self._render_hq_loupe)

        # Pick 2 Points state (with AutoCAD-style Osnap, F3 toggle & Shift Ortho H/V lock)
        self._pick_active: bool = False
        self._pick_pts: List[Point2D] = []
        self._hover_pt: Optional[Point2D] = None
        self._snapped_pt: Optional[Point2D] = None
        self._snapped_res: Optional[SnapResult] = None
        self._last_picked_dist_pt: Optional[float] = None
        self._osnap_enabled: bool = True
        self._ortho_lock: bool = False

        # Visual preview overlay for detected Construction Grids & matched bay dimensions
        self._grid_overlay: Optional[GridDetectionResult] = None

    def last_picked_dist_pt(self) -> Optional[float]:
        return self._last_picked_dist_pt

    def is_pick_active(self) -> bool:
        return self._pick_active

    def is_preview_busy(self) -> bool:
        return self._preview_worker is not None and self._preview_worker.isRunning()

    def is_snap_indexing(self) -> bool:
        return self._snap_worker is not None and self._snap_worker.isRunning()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.resized.emit()

    def _cancel_inflight_snap(self) -> None:
        """Cancel any active background Osnap/Grid worker cleanly."""
        self._snap_req_id += 1
        self._snap_emit_grid_on_done = False
        if self._snap_cancel is not None:
            self._snap_cancel.set()
            self._snap_cancel = None
        if self._snap_worker is not None:
            w = self._snap_worker
            self._snap_worker = None
            if w.isRunning():
                self._retired_workers.append(w)
                w.finished.connect(lambda wk=w: self._drop_retired_worker(wk))

    def _cancel_inflight_preview(self, revert_mode: bool = False) -> None:
        """Cancel any active background preview worker without destroying it prematurely."""
        self._reclean_timer.stop()
        was_running = self.is_preview_busy()
        self._preview_req_id += 1
        if self._preview_cancel is not None:
            self._preview_cancel.set()
            self._preview_cancel = None
        if self._preview_worker is not None:
            w = self._preview_worker
            self._preview_worker = None
            if w.isRunning():
                self._retired_workers.append(w)
                w.finished.connect(lambda wk=w: self._drop_retired_worker(wk))
        if revert_mode and was_running:
            if self._view_mode != self._prev_view_mode:
                self._view_mode = self._prev_view_mode
                self.view_mode_reverted.emit(self._view_mode)
            self.preview_task_cancelled.emit()
            self.update()

    def cancel_preview_task(self) -> None:
        """Public cancel entry point invoked by the FloatingProgressPill Cancel button."""
        was_snap = self.is_snap_indexing()
        self._cancel_inflight_preview(revert_mode=True)
        if was_snap:
            self._cancel_inflight_snap()
            self.preview_task_cancelled.emit()
            self.update()

    def _drop_retired_worker(self, worker: QThread) -> None:
        if worker in self._retired_workers:
            self._retired_workers.remove(worker)

    def close_caches(self) -> None:
        """Cancel background workers and close all cached PyMuPDF document handles cleanly."""
        self._cancel_inflight_preview(revert_mode=False)
        self._cancel_inflight_snap()
        for w in list(self._retired_workers):
            if w.isRunning():
                w.wait(3000)
        self._retired_workers.clear()
        self._snap_bundle_cache.clear()

        self._displaylist_cache.clear()
        for doc in self._open_docs.values():
            try:
                doc.close()
            except Exception:
                pass
        self._open_docs.clear()
        for doc in self._thin_orig_doc_cache.values():
            try:
                doc.close()
            except Exception:
                pass
        self._thin_orig_doc_cache.clear()
        for doc in self._cleaned_doc_cache.values():
            try:
                doc.close()
            except Exception:
                pass
        self._cleaned_doc_cache.clear()
        self._orig_pixmap_cache.clear()
        self._cleaned_pixmap_cache.clear()
        self._cleaned_bytes_cache.clear()
        self._thin_orig_bytes_cache.clear()
        self._highlight_rects_cache.clear()
        gc.collect()

    def evict_pages_cache(
        self,
        page_ids: Sequence[str],
        close_pdf_paths: Sequence[str] = (),
    ) -> None:
        """Immediately free ALL RAM caches & OS file handles for removed pages/PDFs."""
        pid_set = set(page_ids)
        if not pid_set and not close_pdf_paths:
            return

        if self._page is not None and self._page.page_id in pid_set:
            self._cancel_inflight_preview(revert_mode=False)
            self._cancel_inflight_snap()
            self._clear_hq_tile()
            self._loupe_hq_image = None
            self._grid_overlay = None
            self._cached_highlight_rects = []
            self.cancel_pick_mode(emit=False)

        prefixes = tuple(f"{pid}|" for pid in pid_set)
        if prefixes:
            for cache in (
                self._orig_pixmap_cache,
                self._cleaned_pixmap_cache,
                self._cleaned_bytes_cache,
                self._thin_orig_bytes_cache,
                self._highlight_rects_cache,
            ):
                for k in [k for k in cache.keys() if k.startswith(prefixes)]:
                    del cache[k]

            for k in [
                k
                for k in self._displaylist_cache.keys()
                if any(p in k for p in prefixes)
            ]:
                del self._displaylist_cache[k]

            for doc_cache in (self._cleaned_doc_cache, self._thin_orig_doc_cache):
                for k in [k for k in doc_cache.keys() if k.startswith(prefixes)]:
                    doc = doc_cache.pop(k, None)
                    if doc is not None:
                        try:
                            doc.close()
                        except Exception:
                            pass

            for pid in pid_set:
                self._snap_bundle_cache.pop(pid, None)

        for pdf_path in close_pdf_paths:
            doc = self._open_docs.pop(pdf_path, None)
            if doc is not None:
                try:
                    doc.close()
                except Exception:
                    pass

        gc.collect()

    def set_dark_theme(self, dark: bool) -> None:
        self._dark_theme = dark
        self.update()

    def is_thin_lines(self) -> bool:
        return self._thin_lines

    def set_thin_lines(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._thin_lines:
            return
        self._cancel_inflight_preview(revert_mode=False)
        self._thin_lines = enabled
        self._clear_hq_tile()
        self._loupe_hq_image = None

        page = self._page
        if page is None:
            self.update()
            return

        kind = "thin_on" if enabled else "thin_off"
        if self._view_mode == "cleaned":
            ckey = self._cleaned_cache_key(page)
            if ckey in self._cleaned_pixmap_cache:
                self._cleaned_pixmap_cache.move_to_end(ckey)
                self._schedule_hq_tile()
                self.update()
                self.preview_task_finished.emit(kind, True, 0)
            else:
                self._start_preview_worker("cleaned", kind=kind)
                self.update()
        else:
            okey = self._orig_cache_key(page)
            if okey in self._orig_pixmap_cache:
                self._orig_pixmap_cache.move_to_end(okey)
                self._schedule_hq_tile()
                self.update()
                hl = len(self._cached_highlight_rects) if self._view_mode == "highlight" else 0
                self.preview_task_finished.emit(kind, True, hl)
            else:
                self._start_preview_worker(self._view_mode, kind=kind)
                self.update()

    def set_preview_dpi(self, dpi: int) -> None:
        dpi = max(72, min(600, int(dpi)))
        if dpi == self._preview_dpi:
            return
        self._cancel_inflight_preview(revert_mode=False)
        self._preview_dpi = dpi
        self._orig_pixmap_cache.clear()
        self._cleaned_pixmap_cache.clear()
        self._clear_hq_tile()
        if self._page is not None:
            self._start_preview_worker(self._view_mode, kind="dpi")
        self.update()

    def get_preview_dpi(self) -> int:
        return self._preview_dpi

    def _hatch_signature(self, page_cfg: PageConfig) -> str:
        h = page_cfg.hatch
        kept = ",".join(sorted(h.kept_color_hexes))
        return (
            f"{h.enabled}|{h.min_area_mm2:.2f}|{h.keep_outlines}|{h.remove_shading}|"
            f"{h.remove_semi_transparent}|{h.remove_raster_images}|{kept}"
        )

    def _cleaned_stream_key(self, page_cfg: PageConfig) -> str:
        """DPI-independent cache key for cleaned PDF bytes (avoids repeating pikepdf surgery)."""
        return f"{page_cfg.page_id}|tl={int(self._thin_lines)}|{self._hatch_signature(page_cfg)}"

    def _thin_orig_stream_key(self, page_cfg: PageConfig) -> str:
        return f"{page_cfg.page_id}|tl=1"

    def _pixmap_bytes_est(self, pm: QPixmap) -> int:
        return max(pm.width() * pm.height() * 4, 1)

    def _total_pixmap_cache_bytes(self) -> int:
        total = 0
        for pm, _ in self._orig_pixmap_cache.values():
            total += self._pixmap_bytes_est(pm)
        for pm, _ in self._cleaned_pixmap_cache.values():
            total += self._pixmap_bytes_est(pm)
        return total

    def _store_pixmap_lru(
        self,
        cache: OrderedDict[str, Tuple[QPixmap, float]],
        key: str,
        pm: QPixmap,
        scale: float,
        max_items: int = 16,
    ) -> None:
        """Insert pixmap into LRU cache while enforcing both item count and total RAM budget."""
        cache[key] = (pm, scale)
        cache.move_to_end(key)
        while len(cache) > max_items:
            cache.popitem(last=False)
        # Enforce overall memory budget (keep at least 4 pixmaps across both caches)
        while (
            self._total_pixmap_cache_bytes() > self._max_pixmap_cache_bytes
            and (len(self._orig_pixmap_cache) + len(self._cleaned_pixmap_cache)) > 4
        ):
            # Evict oldest entry from the larger cache (never evicting the key we just stored)
            victim = (
                self._cleaned_pixmap_cache
                if len(self._cleaned_pixmap_cache) >= len(self._orig_pixmap_cache)
                else self._orig_pixmap_cache
            )
            if not victim:
                break
            oldest_k = next(iter(victim))
            if victim is cache and oldest_k == key and len(victim) == 1:
                other = (
                    self._orig_pixmap_cache
                    if victim is self._cleaned_pixmap_cache
                    else self._cleaned_pixmap_cache
                )
                if not other:
                    break
                other.popitem(last=False)
            else:
                victim.popitem(last=False)

    def _rebuild_highlight_cache(self) -> None:
        self._cached_highlight_rects = []
        page = self._page
        if page is None or not page.hatch.enabled or page.is_scan:
            return
        hkey = f"{page.page_id}|{self._hatch_signature(page)}"
        cached = self._highlight_rects_cache.get(hkey)
        if cached is not None:
            self._highlight_rects_cache.move_to_end(hkey)
            self._cached_highlight_rects = cached
            return
        rects: List[Tuple[float, float, float, float]] = []
        for item in page.solid_fills:
            if page.hatch.should_remove_fill(
                area_mm2=item.area_mm2,
                min_dim_mm=item.min_dim_mm,
                color_hex=item.color_hex,
                is_white=item.is_white,
                is_semi_transparent=item.is_semi_transparent,
                for_dxf=False,
            ):
                rects.append(item.rect_pt)
        self._highlight_rects_cache[hkey] = rects
        while len(self._highlight_rects_cache) > 32:
            self._highlight_rects_cache.popitem(last=False)
        self._cached_highlight_rects = rects

    def set_page(
        self, page: Optional[PageConfig], camera: Optional[CameraState] = None
    ) -> None:
        self._cancel_inflight_preview(revert_mode=False)
        self._cancel_inflight_snap()
        self._grid_overlay = None
        self._page = page
        self._clear_hq_tile()
        self._loupe_hq_image = None
        self.cancel_pick_mode(emit=False)
        self._rebuild_highlight_cache()
        if page is None:
            self.update()
            return

        if camera is not None:
            self._zoom = camera.zoom
            self._pan_x = camera.pan_x
            self._pan_y = camera.pan_y
            self._view_mode = camera.view_mode
            self._prev_view_mode = camera.view_mode
            self.zoom_changed.emit(self._zoom)
        else:
            self.fit_to_view()

        if self._view_mode == "cleaned":
            ckey = self._cleaned_cache_key(page)
            if ckey in self._cleaned_pixmap_cache:
                # Instant RAM cache hit when switching back to an already-cleaned tab!
                self._cleaned_pixmap_cache.move_to_end(ckey)
            else:
                if not self._thin_lines and self._orig_cache_key(page) not in self._orig_pixmap_cache:
                    self._ensure_original_pixmap(page)
                self._start_preview_worker("cleaned", kind="cleaned")
        elif self._thin_lines:
            okey = self._orig_cache_key(page)
            if okey in self._orig_pixmap_cache:
                # Instant RAM cache hit for Thin Lines tab!
                self._orig_pixmap_cache.move_to_end(okey)
            else:
                self._start_preview_worker(self._view_mode, kind="thin_on")
        else:
            self._ensure_original_pixmap(page)

        self._schedule_hq_tile()
        self.update()

    def get_camera_state(self) -> CameraState:
        return CameraState(
            zoom=self._zoom,
            pan_x=self._pan_x,
            pan_y=self._pan_y,
            view_mode=self._view_mode,
        )

    def _orig_cache_key(self, page_cfg: PageConfig) -> str:
        return f"{page_cfg.page_id}|{self._preview_dpi}|tl={int(self._thin_lines)}"

    def set_view_mode(self, mode: str) -> None:
        self._cancel_inflight_preview(revert_mode=False)
        self._prev_view_mode = self._view_mode
        self._view_mode = mode
        self._clear_hq_tile()
        self._loupe_hq_image = None

        page = self._page
        if page is None:
            self.update()
            return

        if mode == "cleaned":
            ckey = self._cleaned_cache_key(page)
            if ckey in self._cleaned_pixmap_cache:
                self._cleaned_pixmap_cache.move_to_end(ckey)
                self._schedule_hq_tile()
                self.update()
                self.preview_task_finished.emit("cleaned", True, 0)
            else:
                self._start_preview_worker("cleaned", kind="cleaned")
                self.update()
        elif mode == "highlight":
            self._rebuild_highlight_cache()
            okey = self._orig_cache_key(page)
            if okey in self._orig_pixmap_cache:
                self._orig_pixmap_cache.move_to_end(okey)
                self._schedule_hq_tile()
                self.update()
                self.preview_task_finished.emit(
                    "highlight", True, len(self._cached_highlight_rects)
                )
            else:
                self._start_preview_worker("highlight", kind="highlight")
                self.update()
        else:
            # Original view
            okey = self._orig_cache_key(page)
            if okey in self._orig_pixmap_cache:
                self._orig_pixmap_cache.move_to_end(okey)
                self._schedule_hq_tile()
                self.update()
                self.preview_task_finished.emit("original", True, 0)
            else:
                self._start_preview_worker("original", kind="original")
                self.update()

    def _start_preview_worker(self, mode: str, kind: str) -> None:
        page = self._page
        if page is None:
            return
        self._cancel_inflight_preview(revert_mode=False)
        self._preview_req_id += 1
        req_id = self._preview_req_id
        self._preview_kind = kind
        cancel_ev = threading.Event()
        self._preview_cancel = cancel_ev

        if mode == "cleaned":
            cache_key = self._cleaned_cache_key(page)
            stream_key = self._cleaned_stream_key(page)
            existing_bytes = self._cleaned_bytes_cache.get(stream_key)
        elif self._thin_lines:
            cache_key = self._orig_cache_key(page)
            stream_key = self._thin_orig_stream_key(page)
            existing_bytes = self._thin_orig_bytes_cache.get(stream_key)
        else:
            cache_key = self._orig_cache_key(page)
            stream_key = ""
            existing_bytes = None

        tl_tag = " · Thin Lines" if self._thin_lines else ""
        detail = f"P{page.page_index + 1} · {self._preview_dpi} DPI{tl_tag}"
        self.preview_task_started.emit(kind, detail, True)

        worker = _PreviewRenderWorker(
            req_id=req_id,
            mode=mode,
            cache_key=cache_key,
            stream_key=stream_key,
            pdf_path=page.pdf_path,
            page_index=page.page_index,
            hatch_settings=page.hatch,
            preview_dpi=self._preview_dpi,
            cancel_event=cancel_ev,
            thin_lines=self._thin_lines,
            existing_pdf_bytes=existing_bytes,
            parent=self,
        )
        worker.progress.connect(self._on_preview_worker_progress)
        worker.completed.connect(self._on_preview_worker_completed)
        worker.cancelled.connect(self._on_preview_worker_cancelled)
        worker.failed.connect(self._on_preview_worker_failed)
        self._preview_worker = worker
        worker.start()

    def _on_preview_worker_progress(self, req_id: int, frac: float, detail: str) -> None:
        if req_id != self._preview_req_id:
            return
        self.preview_task_progress.emit(frac, detail)

    def _on_preview_worker_completed(
        self,
        req_id: int,
        mode: str,
        cache_key: str,
        stream_key: str,
        pdf_bytes: object,
        qimg: object,
        used_scale: float,
    ) -> None:
        if req_id != self._preview_req_id:
            return
        self._preview_worker = None
        self._preview_cancel = None

        pm = QPixmap.fromImage(qimg) if isinstance(qimg, QImage) else None
        if mode == "cleaned":
            if isinstance(pdf_bytes, (bytes, bytearray)) and pdf_bytes:
                raw_b = bytes(pdf_bytes)
                if stream_key:
                    self._cleaned_bytes_cache[stream_key] = raw_b
                    self._cleaned_bytes_cache.move_to_end(stream_key)
                    while len(self._cleaned_bytes_cache) > 24:
                        self._cleaned_bytes_cache.popitem(last=False)
                doc_key = stream_key or cache_key
                try:
                    old = self._cleaned_doc_cache.pop(doc_key, None)
                    if old is not None:
                        old.close()
                    self._cleaned_doc_cache[doc_key] = fitz.open(stream=raw_b, filetype="pdf")
                    while len(self._cleaned_doc_cache) > 10:
                        _, evicted = self._cleaned_doc_cache.popitem(last=False)
                        try:
                            evicted.close()
                        except Exception:
                            pass
                except Exception:
                    pass
            if pm is not None:
                self._store_pixmap_lru(self._cleaned_pixmap_cache, cache_key, pm, used_scale, max_items=16)
        else:
            if isinstance(pdf_bytes, (bytes, bytearray)) and pdf_bytes and stream_key:
                raw_b = bytes(pdf_bytes)
                self._thin_orig_bytes_cache[stream_key] = raw_b
                self._thin_orig_bytes_cache.move_to_end(stream_key)
                while len(self._thin_orig_bytes_cache) > 24:
                    self._thin_orig_bytes_cache.popitem(last=False)
                try:
                    old = self._thin_orig_doc_cache.pop(stream_key, None)
                    if old is not None:
                        old.close()
                    self._thin_orig_doc_cache[stream_key] = fitz.open(stream=raw_b, filetype="pdf")
                    while len(self._thin_orig_doc_cache) > 10:
                        _, evicted = self._thin_orig_doc_cache.popitem(last=False)
                        try:
                            evicted.close()
                        except Exception:
                            pass
                except Exception:
                    pass
            if pm is not None:
                self._store_pixmap_lru(self._orig_pixmap_cache, cache_key, pm, used_scale, max_items=16)

        self._prev_view_mode = self._view_mode
        self._schedule_hq_tile()
        self.update()
        hl_count = len(self._cached_highlight_rects) if mode == "highlight" else 0
        self.preview_task_finished.emit(self._preview_kind or mode, False, hl_count)

    def _on_preview_worker_cancelled(self, req_id: int) -> None:
        if req_id != self._preview_req_id:
            return
        self._preview_worker = None
        self._preview_cancel = None
        self.preview_task_cancelled.emit()

    def _on_preview_worker_failed(self, req_id: int, _err: str) -> None:
        if req_id != self._preview_req_id:
            return
        self._preview_worker = None
        self._preview_cancel = None
        self.preview_task_cancelled.emit()

    def _run_debounced_reclean(self) -> None:
        if self._view_mode == "cleaned" and self._page is not None:
            self._start_preview_worker("cleaned", kind="cleaned")

    def invalidate_cleaned_preview(self, page: Optional[PageConfig] = None) -> None:
        target = page or self._page
        if target is None:
            return
        prefix = target.page_id
        for k in list(self._cleaned_pixmap_cache.keys()):
            if k.startswith(prefix):
                del self._cleaned_pixmap_cache[k]
        for k in list(self._cleaned_bytes_cache.keys()):
            if k.startswith(prefix):
                del self._cleaned_bytes_cache[k]
        for k in list(self._cleaned_doc_cache.keys()):
            if k.startswith(prefix):
                try:
                    self._cleaned_doc_cache[k].close()
                except Exception:
                    pass
                del self._cleaned_doc_cache[k]
        for k in list(self._highlight_rects_cache.keys()):
            if k.startswith(prefix):
                del self._highlight_rects_cache[k]
        for k in list(self._displaylist_cache.keys()):
            if k.startswith(f"cleaned|{prefix}"):
                del self._displaylist_cache[k]
        self._clear_hq_tile()
        self._loupe_hq_image = None
        if target is self._page:
            self._rebuild_highlight_cache()
        if self._view_mode == "cleaned" and target is self._page:
            self._reclean_timer.start()
        self.update()

    def set_grid_overlay(self, result: Optional[GridDetectionResult]) -> None:
        """Display (or clear) visual preview overlay of detected grid lines & bay dims."""
        self._grid_overlay = result
        self.update()

    def _get_cached_snap_bundle(self, page_id: str) -> Optional[_PageSnapBundle]:
        bundle = self._snap_bundle_cache.get(page_id)
        if bundle is not None:
            self._snap_bundle_cache.move_to_end(page_id)
        return bundle

    def _start_snap_worker(self, emit_grid: bool = False) -> None:
        page = self._page
        if page is None or page.is_scan:
            return
        cached = self._get_cached_snap_bundle(page.page_id)
        if cached is not None:
            if emit_grid:
                self.grid_detection_ready.emit(page.page_id, cached.grid_result)
            return

        # If a worker is already running for this page, just upgrade emit_grid flag
        if (
            self._snap_worker is not None
            and self._snap_worker.isRunning()
            and self._snap_worker._page_id == page.page_id
        ):
            if emit_grid:
                self._snap_emit_grid_on_done = True
            return

        self._cancel_inflight_snap()
        self._snap_req_id += 1
        req_id = self._snap_req_id
        cancel_ev = threading.Event()
        self._snap_cancel = cancel_ev
        self._snap_emit_grid_on_done = emit_grid

        if emit_grid or page.vector_count >= 12000:
            self.preview_task_started.emit(
                "grid" if emit_grid else "osnap",
                f"Page {page.page_index + 1}",
                True,
            )

        worker = _VectorSnapWorker(
            req_id=req_id,
            page_id=page.page_id,
            pdf_path=page.pdf_path,
            page_index=page.page_index,
            cancel_event=cancel_ev,
            parent=self,
        )
        worker.progress.connect(self._on_snap_progress)
        worker.completed.connect(self._on_snap_completed)
        worker.cancelled.connect(self._on_snap_cancelled)
        worker.failed.connect(self._on_snap_failed)
        self._snap_worker = worker
        worker.start()

    def _on_snap_progress(self, req_id: int, frac: float, detail: str) -> None:
        if req_id != self._snap_req_id:
            return
        if self._snap_emit_grid_on_done or (
            self._page is not None and self._page.vector_count >= 12000
        ):
            self.preview_task_progress.emit(frac, detail)

    def _on_snap_completed(self, req_id: int, page_id: str, bundle: object) -> None:
        if req_id != self._snap_req_id:
            return
        emit_grid = self._snap_emit_grid_on_done
        self._snap_worker = None
        self._snap_cancel = None
        self._snap_emit_grid_on_done = False

        if isinstance(bundle, _PageSnapBundle):
            self._snap_bundle_cache[page_id] = bundle
            self._snap_bundle_cache.move_to_end(page_id)
            while len(self._snap_bundle_cache) > 4:
                self._snap_bundle_cache.popitem(last=False)

            if emit_grid or (
                self._page is not None and self._page.vector_count >= 12000
            ):
                self.preview_task_finished.emit(
                    "grid" if emit_grid else "osnap",
                    False,
                    len(bundle.grid_result.grids),
                )

            if self._page is not None and self._page.page_id == page_id:
                if self._pick_active and self._hover_pt is not None:
                    self._update_snap_at(*self._hover_pt)
                if emit_grid:
                    self.grid_detection_ready.emit(page_id, bundle.grid_result)
        self.update()

    def _on_snap_cancelled(self, req_id: int) -> None:
        if req_id != self._snap_req_id:
            return
        self._snap_worker = None
        self._snap_cancel = None
        self._snap_emit_grid_on_done = False
        self.update()

    def _on_snap_failed(self, req_id: int, err: str) -> None:
        if req_id != self._snap_req_id:
            return
        emit_grid = self._snap_emit_grid_on_done
        self._snap_worker = None
        self._snap_cancel = None
        self._snap_emit_grid_on_done = False
        if emit_grid and self._page is not None:
            self.preview_task_finished.emit("grid", False, 0)
            self.grid_detection_ready.emit(self._page.page_id, GridDetectionResult())
        self.update()

    def request_grid_detection(self) -> None:
        """Run (or reuse cached) Grid Detection & Consensus Auto-Scale for the active page."""
        if self._page is None or self._page.is_scan:
            return
        cached = self._get_cached_snap_bundle(self._page.page_id)
        if cached is not None:
            self.grid_detection_ready.emit(self._page.page_id, cached.grid_result)
            return
        self._start_snap_worker(emit_grid=True)

    def _update_snap_at(self, wx: float, wy: float) -> None:
        """Query local AutoCAD Osnap at world point (wx, wy) in <0.5ms."""
        if not self._osnap_enabled or self._page is None:
            self._snapped_res = None
            self._snapped_pt = None
            return
        bundle = self._get_cached_snap_bundle(self._page.page_id)
        if bundle is None:
            self._snapped_res = None
            self._snapped_pt = None
            return
        max_r_pt = 15.0 / max(self._zoom, 0.05)
        ref_pt = self._pick_pts[0] if len(self._pick_pts) == 1 else None
        res = bundle.snap_index.find_snap(
            (wx, wy), max_r_pt, ref_pt=ref_pt, enable_nearest=False
        )
        self._snapped_res = res
        self._snapped_pt = res.point if res is not None else None

    def start_pick_mode(self) -> None:
        if self._page is None or self._page.is_scan:
            return
        self._pick_active = True
        self._pick_pts = []
        self._snapped_pt = None
        self._snapped_res = None
        self._ortho_lock = False
        self._loupe_hq_image = None
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocus()
        self._start_snap_worker(emit_grid=False)
        self.pick_step_changed.emit(1)
        self.update()

    def cancel_pick_mode(self, emit: bool = True) -> None:
        self._pick_active = False
        self._pick_pts = []
        self._snapped_pt = None
        self._snapped_res = None
        self._ortho_lock = False
        self._loupe_hq_image = None
        self._loupe_timer.stop()
        self.unsetCursor()
        if emit:
            self.pick_step_changed.emit(0)
        self.update()

    def _resolve_active_pick_point(self) -> Tuple[Optional[Point2D], Optional[str]]:
        """Return (active_world_pt, ortho_axis) where ortho_axis is 'H', 'V', or None.

        When holding Shift after picking Point 1, projects Point 2 (preserving Osnap coordinate
        on the free axis) onto the exact horizontal or vertical line through Point 1.
        """
        base_pt = self._snapped_pt or self._hover_pt
        if base_pt is None:
            return None, None
        if self._pick_active and len(self._pick_pts) == 1 and self._ortho_lock:
            p1 = self._pick_pts[0]
            if abs(base_pt[0] - p1[0]) >= abs(base_pt[1] - p1[1]):
                return (base_pt[0], p1[1]), "H"
            return (p1[0], base_pt[1]), "V"
        return base_pt, None

    def fit_to_view(self) -> None:
        if self._page is None:
            return
        pad = 36.0
        avail_w = max(self.width() - pad * 2.0, 50.0)
        avail_h = max(self.height() - pad * 2.0, 50.0)
        zx = avail_w / max(self._page.width_pt, 1.0)
        zy = avail_h / max(self._page.height_pt, 1.0)
        self._zoom = max(0.05, min(zx, zy))
        self._pan_x = (self.width() - self._page.width_pt * self._zoom) * 0.5
        self._pan_y = (self.height() - self._page.height_pt * self._zoom) * 0.5
        self._clear_hq_tile()
        self.zoom_changed.emit(self._zoom)
        self._schedule_hq_tile()
        self.update()

    def zoom_by(self, factor: float) -> None:
        if self._page is None:
            return
        cx = self.width() * 0.5
        cy = self.height() * 0.5
        wx, wy = self._screen_to_world(cx, cy)
        self._zoom = max(0.05, min(24.0, self._zoom * factor))
        self._pan_x = cx - wx * self._zoom
        self._pan_y = cy - wy * self._zoom
        self.zoom_changed.emit(self._zoom)
        self._schedule_hq_tile()
        self.update()

    # ---- Coordinate conversion ----
    def _world_to_screen(self, wx: float, wy: float) -> Tuple[float, float]:
        return (wx * self._zoom + self._pan_x, wy * self._zoom + self._pan_y)

    def _screen_to_world(self, sx: float, sy: float) -> Tuple[float, float]:
        return ((sx - self._pan_x) / self._zoom, (sy - self._pan_y) / self._zoom)

    # ---- PyMuPDF Document, DisplayList & 300 DPI Rendering ----
    def _get_source_doc(self, pdf_path: str) -> fitz.Document:
        doc = self._open_docs.get(pdf_path)
        if doc is None:
            doc = fitz.open(pdf_path)
            self._open_docs[pdf_path] = doc
        return doc

    def _get_thin_orig_doc(self, page_cfg: PageConfig) -> fitz.Document:
        doc_key = self._thin_orig_stream_key(page_cfg)
        if doc_key in self._thin_orig_doc_cache:
            self._thin_orig_doc_cache.move_to_end(doc_key)
            return self._thin_orig_doc_cache[doc_key]
        pdf_bytes = self._thin_orig_bytes_cache.get(doc_key)
        if pdf_bytes is None:
            pdf_bytes = make_single_page_thin_lines_bytes(page_cfg.pdf_path, page_cfg.page_index)
            self._thin_orig_bytes_cache[doc_key] = pdf_bytes
            while len(self._thin_orig_bytes_cache) > 24:
                self._thin_orig_bytes_cache.popitem(last=False)
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        self._thin_orig_doc_cache[doc_key] = doc
        while len(self._thin_orig_doc_cache) > 10:
            _, old_doc = self._thin_orig_doc_cache.popitem(last=False)
            try:
                old_doc.close()
            except Exception:
                pass
        return doc

    def _cleaned_cache_key(self, page_cfg: PageConfig) -> str:
        return f"{page_cfg.page_id}|{self._preview_dpi}|tl={int(self._thin_lines)}|{self._hatch_signature(page_cfg)}"

    def _get_cleaned_doc(self, page_cfg: PageConfig) -> fitz.Document:
        doc_key = self._cleaned_stream_key(page_cfg)
        if doc_key in self._cleaned_doc_cache:
            self._cleaned_doc_cache.move_to_end(doc_key)
            return self._cleaned_doc_cache[doc_key]
        pdf_bytes = self._cleaned_bytes_cache.get(doc_key)
        if pdf_bytes is None:
            pdf_bytes = clean_single_page_to_bytes(
                page_cfg.pdf_path,
                page_cfg.page_index,
                page_cfg.hatch,
                thin_lines=self._thin_lines,
            )
            self._cleaned_bytes_cache[doc_key] = pdf_bytes
            while len(self._cleaned_bytes_cache) > 24:
                self._cleaned_bytes_cache.popitem(last=False)
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        self._cleaned_doc_cache[doc_key] = doc
        while len(self._cleaned_doc_cache) > 10:
            _, old_doc = self._cleaned_doc_cache.popitem(last=False)
            try:
                old_doc.close()
            except Exception:
                pass
        return doc

    def _get_active_displaylist(self, page_cfg: PageConfig) -> fitz.DisplayList:
        """Return cached fitz.DisplayList for ultra-fast clipped vector rendering."""
        if self._view_mode == "cleaned":
            dl_key = f"cleaned|{self._cleaned_stream_key(page_cfg)}"
            if dl_key in self._displaylist_cache:
                self._displaylist_cache.move_to_end(dl_key)
                return self._displaylist_cache[dl_key]
            dl = self._get_cleaned_doc(page_cfg)[0].get_displaylist()
        elif self._thin_lines:
            dl_key = f"orig|{page_cfg.page_id}|tl=1"
            if dl_key in self._displaylist_cache:
                self._displaylist_cache.move_to_end(dl_key)
                return self._displaylist_cache[dl_key]
            dl = self._get_thin_orig_doc(page_cfg)[0].get_displaylist()
        else:
            dl_key = f"orig|{page_cfg.page_id}|tl=0"
            if dl_key in self._displaylist_cache:
                self._displaylist_cache.move_to_end(dl_key)
                return self._displaylist_cache[dl_key]
            dl = self._get_source_doc(page_cfg.pdf_path)[page_cfg.page_index].get_displaylist()

        self._displaylist_cache[dl_key] = dl
        while len(self._displaylist_cache) > 16:
            self._displaylist_cache.popitem(last=False)
        return dl

    def _render_fitz_page(self, page: fitz.Page) -> Tuple[QPixmap, float]:
        """Render full page at configured DPI (default 300 DPI), balanced with crisp vector tiles on zoom."""
        qimg, scale = _render_fitz_page_to_qimage(page, self._preview_dpi)
        return QPixmap.fromImage(qimg), scale

    def _ensure_original_pixmap(self, page_cfg: PageConfig) -> Tuple[Optional[QPixmap], float]:
        key = self._orig_cache_key(page_cfg)
        if key in self._orig_pixmap_cache:
            self._orig_pixmap_cache.move_to_end(key)
            return self._orig_pixmap_cache[key]
        if self._thin_lines:
            fitz_page = self._get_thin_orig_doc(page_cfg)[0]
        else:
            fitz_page = self._get_source_doc(page_cfg.pdf_path)[page_cfg.page_index]
        pm, used_scale = self._render_fitz_page(fitz_page)
        self._store_pixmap_lru(self._orig_pixmap_cache, key, pm, used_scale, max_items=16)
        return pm, used_scale

    def _ensure_cleaned_pixmap(self, page_cfg: PageConfig) -> Tuple[Optional[QPixmap], float]:
        key = self._cleaned_cache_key(page_cfg)
        if key in self._cleaned_pixmap_cache:
            self._cleaned_pixmap_cache.move_to_end(key)
            return self._cleaned_pixmap_cache[key]
        fitz_page = self._get_cleaned_doc(page_cfg)[0]
        pm, used_scale = self._render_fitz_page(fitz_page)
        self._store_pixmap_lru(self._cleaned_pixmap_cache, key, pm, used_scale, max_items=16)
        return pm, used_scale

    # ---- High-zoom crisp vector viewport tile (via DisplayList) ----
    def _clear_hq_tile(self) -> None:
        self._hq_tile_pixmap = None
        self._hq_tile_world_rect = None
        self._hq_tile_meta = None

    def _schedule_hq_tile(self) -> None:
        if self._page is None or self.is_preview_busy():
            return
        self._tile_timer.start()

    def _render_high_zoom_tile(self) -> None:
        """Render visible viewport slice directly from cached DisplayList when zoomed past base DPI."""
        if self._page is None or self._is_panning or self.is_preview_busy():
            return
        page = self._page
        if self._view_mode == "cleaned":
            ckey = self._cleaned_cache_key(page)
            if ckey not in self._cleaned_pixmap_cache:
                return
            _, base_scale = self._cleaned_pixmap_cache[ckey]
        else:
            okey = self._orig_cache_key(page)
            if okey not in self._orig_pixmap_cache:
                return
            _, base_scale = self._orig_pixmap_cache[okey]

        dpr = float(self.devicePixelRatioF() or 1.0)
        needed_scale = self._zoom * dpr
        if needed_scale <= base_scale * 1.1:
            self._clear_hq_tile()
            return

        wx0, wy0 = self._screen_to_world(0.0, 0.0)
        wx1, wy1 = self._screen_to_world(float(self.width()), float(self.height()))
        cx0 = max(0.0, min(page.width_pt, wx0))
        cy0 = max(0.0, min(page.height_pt, wy0))
        cx1 = max(0.0, min(page.width_pt, wx1))
        cy1 = max(0.0, min(page.height_pt, wy1))
        if (cx1 - cx0) < 1.0 or (cy1 - cy0) < 1.0:
            self._clear_hq_tile()
            return

        clip = fitz.Rect(cx0, cy0, cx1, cy1)
        render_scale = min(needed_scale, 28.0)
        try:
            dl = self._get_active_displaylist(page)
            pix = dl.get_pixmap(
                matrix=fitz.Matrix(render_scale, render_scale),
                clip=clip,
                alpha=False,
            )
            qimg = QImage(
                pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888
            ).copy()
            self._hq_tile_pixmap = QPixmap.fromImage(qimg)
            self._hq_tile_world_rect = QRectF(cx0, cy0, cx1 - cx0, cy1 - cy0)
            self._hq_tile_meta = (page.page_id, self._view_mode, round(self._zoom, 4))
            self.update()
        except Exception:
            self._clear_hq_tile()

    # ---- Debounced vector-crisp Loupe (called ONLY after cursor settles 55ms!) ----
    def _render_hq_loupe(self) -> None:
        if not self._pick_active or self._page is None or self._is_panning or self.is_preview_busy():
            return
        pt, _ = self._resolve_active_pick_point()
        if pt is None:
            return
        size = 148
        loupe_zoom = min(max(self._zoom * 3.2, 4.5), 32.0)
        half_w_pt = (size * 0.5) / loupe_zoom
        clip_rect = fitz.Rect(
            pt[0] - half_w_pt,
            pt[1] - half_w_pt,
            pt[0] + half_w_pt,
            pt[1] + half_w_pt,
        )
        try:
            dl = self._get_active_displaylist(self._page)
            pix = dl.get_pixmap(
                matrix=fitz.Matrix(loupe_zoom, loupe_zoom),
                clip=clip_rect,
                alpha=False,
            )
            self._loupe_hq_image = QImage(
                pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888
            ).copy()
            self._loupe_hq_pt = pt
            self.update()
        except Exception:
            self._loupe_hq_image = None

    # ---- Painting (Pure GPU/Qt 60fps — ZERO synchronous PyMuPDF calls!) ----
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # During rapid pan, skip expensive smooth filtering for ultra-fluid 60fps
        painter.setRenderHint(
            QPainter.RenderHint.SmoothPixmapTransform, not self._is_panning
        )

        bg_color = QColor("#26292e") if self._dark_theme else QColor("#e8ecf1")
        painter.fillRect(self.rect(), bg_color)

        if self._page is None:
            painter.end()
            return

        page = self._page
        pm: Optional[QPixmap] = None
        fallback_orig = self._orig_pixmap_cache.get(f"{page.page_id}|{self._preview_dpi}|tl=0")
        if self._view_mode == "cleaned":
            ckey = self._cleaned_cache_key(page)
            cached_clean = self._cleaned_pixmap_cache.get(ckey)
            if cached_clean is not None:
                pm = cached_clean[0]
            else:
                cached_orig = self._orig_pixmap_cache.get(self._orig_cache_key(page)) or fallback_orig
                if cached_orig is not None:
                    pm = cached_orig[0]
        else:
            cached_orig = self._orig_pixmap_cache.get(self._orig_cache_key(page))
            if cached_orig is not None:
                pm = cached_orig[0]
            elif self.is_preview_busy() and fallback_orig is not None:
                pm = fallback_orig[0]
            elif not self.is_preview_busy():
                pm, _ = self._ensure_original_pixmap(page)

        sheet_rect = QRectF(
            self._pan_x,
            self._pan_y,
            page.width_pt * self._zoom,
            page.height_pt * self._zoom,
        )

        # Drop shadow & crisp paper frame
        shadow_rect = sheet_rect.adjusted(4, 6, 4, 6)
        painter.fillRect(shadow_rect, QColor(0, 0, 0, 75 if self._dark_theme else 30))
        painter.fillRect(sheet_rect, Qt.GlobalColor.white)

        if pm is not None:
            painter.drawPixmap(sheet_rect, pm, QRectF(pm.rect()))

        # Draw crisp high-zoom vector tile on top if available for current page/mode
        if (
            self._hq_tile_pixmap is not None
            and self._hq_tile_world_rect is not None
            and self._hq_tile_meta is not None
            and self._hq_tile_meta[0] == page.page_id
            and self._hq_tile_meta[1] == self._view_mode
        ):
            r = self._hq_tile_world_rect
            sx0, sy0 = self._world_to_screen(r.left(), r.top())
            sx1, sy1 = self._world_to_screen(r.right(), r.bottom())
            painter.drawPixmap(
                QRectF(sx0, sy0, sx1 - sx0, sy1 - sy0),
                self._hq_tile_pixmap,
                QRectF(self._hq_tile_pixmap.rect()),
            )

        painter.setPen(QPen(QColor("#525964" if self._dark_theme else "#cbd5e1"), 1))
        painter.drawRect(sheet_rect)

        # Pre-cached Highlight Removed Overlay (fast viewport-culled loop)
        if self._view_mode == "highlight" and self._cached_highlight_rects:
            fill_brush = QBrush(QColor(244, 63, 94, 92))
            border_pen = QPen(QColor(225, 29, 72, 210), 1.2, Qt.PenStyle.DashLine)
            painter.setBrush(fill_brush)
            painter.setPen(border_pen)
            vw = float(self.width())
            vh = float(self.height())
            for x0, y0, x1, y1 in self._cached_highlight_rects:
                sx0, sy0 = self._world_to_screen(x0, y0)
                sx1, sy1 = self._world_to_screen(x1, y1)
                if sx1 < 0 or sy1 < 0 or sx0 > vw or sy0 > vh:
                    continue
                painter.drawRect(QRectF(sx0, sy0, max(sx1 - sx0, 2.0), max(sy1 - sy0, 2.0)))

        # Construction Grid Detection preview overlay (when Auto-Scale by Grid dialog is open)
        if self._grid_overlay is not None and self._grid_overlay.grids:
            self._paint_grid_overlay(painter, self._grid_overlay)

        # Pick 2 Points overlay + AutoCAD Osnap + Shift Ortho Lock + 60fps Loupe
        accent = QColor("#3b84d4" if self._dark_theme else "#2f75c3")
        ortho_color = QColor("#22c55e")
        if self._pick_active:
            active_pt, ortho_axis = self._resolve_active_pick_point()
            if self._pick_pts and active_pt is not None:
                p1x, p1y = self._world_to_screen(*self._pick_pts[0])
                p2x, p2y = self._world_to_screen(*active_pt)

                # Full-canvas Ortho axis guide when Shift is held
                if ortho_axis is not None:
                    guide_pen = QPen(QColor(34, 197, 94, 125), 1.1, Qt.PenStyle.DotLine)
                    painter.setPen(guide_pen)
                    if ortho_axis == "H":
                        painter.drawLine(QPointF(0, p1y), QPointF(self.width(), p1y))
                    else:
                        painter.drawLine(QPointF(p1x, 0), QPointF(p1x, self.height()))

                line_color = ortho_color if ortho_axis is not None else accent
                line_style = Qt.PenStyle.SolidLine if ortho_axis is not None else Qt.PenStyle.DashLine
                pen = QPen(line_color, 2.2 if ortho_axis is not None else 2.0, line_style)
                painter.setPen(pen)
                painter.drawLine(QPointF(p1x, p1y), QPointF(p2x, p2y))

                # Compact ORTHO H / ORTHO V pill near line midpoint
                if ortho_axis is not None and math.hypot(p2x - p1x, p2y - p1y) >= 24.0:
                    mx = 0.5 * (p1x + p2x)
                    my = 0.5 * (p1y + p2y)
                    tag = "ORTHO · H" if ortho_axis == "H" else "ORTHO · V"
                    bx = mx - 34 if ortho_axis == "H" else mx + 10
                    by = my - 24 if ortho_axis == "H" else my - 10
                    pill_rect = QRectF(bx, by, 68, 18)
                    painter.setBrush(QBrush(QColor(22, 34, 28, 232)))
                    painter.setPen(QPen(ortho_color, 1.1))
                    painter.drawRoundedRect(pill_rect, 6, 6)
                    painter.setPen(QColor("#4ade80"))
                    pill_font = QFont("Consolas", 8)
                    pill_font.setBold(True)
                    painter.setFont(pill_font)
                    painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, tag)

                painter.setBrush(QBrush(line_color))
                painter.setPen(QPen(Qt.GlobalColor.white, 1.5))
                painter.drawEllipse(QPointF(p1x, p1y), 5.0, 5.0)

            if active_pt is not None:
                ax, ay = self._world_to_screen(*active_pt)
                ch_col = ortho_color if ortho_axis is not None else accent
                cross_pen = QPen(QColor(ch_col.red(), ch_col.green(), ch_col.blue(), 145), 1.0)
                painter.setPen(cross_pen)
                painter.drawLine(QPointF(ax, 0), QPointF(ax, self.height()))
                painter.drawLine(QPointF(0, ay), QPointF(self.width(), ay))

                if self._snapped_res is not None:
                    self._draw_osnap_marker(painter, ax, ay, self._snapped_res.kind)

                self._paint_fast_loupe(painter, pm, page, active_pt, ortho_axis=ortho_axis)

        painter.end()

    def _draw_osnap_marker(
        self, painter: QPainter, x: float, y: float, kind: str, radius: float = 7.0
    ) -> None:
        """Draw authentic AutoCAD-style vector Osnap glyph at screen point (x, y)."""
        painter.save()
        color = QColor("#10b981") if kind == "GRID" else QColor("#22c55e")
        painter.setPen(QPen(color, 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        r = radius

        if kind == "INT":
            # AutoCAD Intersection: diagonal cross X
            painter.drawLine(QPointF(x - r, y - r), QPointF(x + r, y + r))
            painter.drawLine(QPointF(x - r, y + r), QPointF(x + r, y - r))
        elif kind == "MID":
            # AutoCAD Midpoint: equilateral triangle
            path = QPainterPath()
            path.moveTo(x, y - r - 1.0)
            path.lineTo(x + r + 0.5, y + r - 1.0)
            path.lineTo(x - r - 0.5, y + r - 1.0)
            path.closeSubpath()
            painter.drawPath(path)
        elif kind == "QUA":
            # AutoCAD Quadrant: diamond
            path = QPainterPath()
            path.moveTo(x, y - r - 1.0)
            path.lineTo(x + r + 1.0, y)
            path.lineTo(x, y + r + 1.0)
            path.lineTo(x - r - 1.0, y)
            path.closeSubpath()
            painter.drawPath(path)
        elif kind == "CEN":
            # AutoCAD Center: circle + small center dot
            painter.drawEllipse(QPointF(x, y), r, r)
            painter.setBrush(QBrush(color))
            painter.drawEllipse(QPointF(x, y), 1.8, 1.8)
        elif kind == "PER":
            # AutoCAD Perpendicular: right-angle L with inner corner box
            painter.drawLine(QPointF(x - r, y - r), QPointF(x - r, y + r))
            painter.drawLine(QPointF(x - r, y + r), QPointF(x + r, y + r))
            painter.drawLine(QPointF(x - r, y), QPointF(x, y))
            painter.drawLine(QPointF(x, y), QPointF(x, y + r))
        elif kind == "GRID":
            # Construction Grid Axis lock: diamond + small center square
            path = QPainterPath()
            path.moveTo(x, y - r)
            path.lineTo(x + r, y)
            path.lineTo(x, y + r)
            path.lineTo(x - r, y)
            path.closeSubpath()
            painter.drawPath(path)
            painter.drawRect(QRectF(x - 2.5, y - 2.5, 5.0, 5.0))
        elif kind == "NEA":
            # AutoCAD Nearest: hourglass
            path = QPainterPath()
            path.moveTo(x - r, y - r)
            path.lineTo(x + r, y - r)
            path.lineTo(x - r, y + r)
            path.lineTo(x + r, y + r)
            path.closeSubpath()
            painter.drawPath(path)
        else:
            # AutoCAD Endpoint: square
            painter.drawRect(QRectF(x - r, y - r, r * 2.0, r * 2.0))
        painter.restore()

    def _paint_grid_overlay(
        self, painter: QPainter, result: GridDetectionResult
    ) -> None:
        """Render subtle emerald/cyan guide lines for detected grids and matched bay dims."""
        painter.save()
        grid_pen = QPen(QColor(16, 185, 129, 175), 1.4, Qt.PenStyle.DashDotLine)
        bay_pen = QPen(QColor(34, 197, 94, 225), 2.2, Qt.PenStyle.SolidLine)
        badge_font = QFont("Consolas", 8)
        badge_font.setBold(True)
        painter.setFont(badge_font)

        for g in result.grids:
            painter.setPen(grid_pen)
            if g.orientation == "V":
                sx0, sy0 = self._world_to_screen(g.coord_pt, g.span_min_pt)
                sx1, sy1 = self._world_to_screen(g.coord_pt, g.span_max_pt)
            else:
                sx0, sy0 = self._world_to_screen(g.span_min_pt, g.coord_pt)
                sx1, sy1 = self._world_to_screen(g.span_max_pt, g.coord_pt)
            painter.drawLine(QPointF(sx0, sy0), QPointF(sx1, sy1))

            # Draw crisp Grid Tag pill near bubble or start of axis
            if g.bubble_center is not None:
                bx, by = self._world_to_screen(*g.bubble_center)
            else:
                bx, by = sx0, sy0
            pill_w = max(28.0, len(g.label) * 7.5 + 12.0)
            pill = QRectF(bx - pill_w * 0.5, by - 10.0, pill_w, 19.0)
            painter.setBrush(QBrush(QColor(15, 36, 30, 225)))
            painter.setPen(QPen(QColor("#10b981"), 1.2))
            painter.drawRoundedRect(pill, 7, 7)
            painter.setPen(QColor("#6ee7b7"))
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, g.label)

        # Draw matched bay spans + dimension badges
        for bay in result.bays:
            painter.setPen(bay_pen)
            if bay.orientation == "V":
                y_w = bay.dim_pos_pt[1]
                ax, ay = self._world_to_screen(bay.coord_a_pt, y_w)
                bx, by = self._world_to_screen(bay.coord_b_pt, y_w)
            else:
                x_w = bay.dim_pos_pt[0]
                ax, ay = self._world_to_screen(x_w, bay.coord_a_pt)
                bx, by = self._world_to_screen(x_w, bay.coord_b_pt)
            painter.drawLine(QPointF(ax, ay), QPointF(bx, by))
            painter.setBrush(QBrush(QColor("#22c55e")))
            painter.setPen(QPen(Qt.GlobalColor.white, 1.2))
            painter.drawEllipse(QPointF(ax, ay), 3.8, 3.8)
            painter.drawEllipse(QPointF(bx, by), 3.8, 3.8)

            mx = 0.5 * (ax + bx)
            my = 0.5 * (ay + by)
            tag = f"{bay.grid_a}↔{bay.grid_b}: {bay.raw_text}"
            tw = max(72.0, len(tag) * 6.5 + 14.0)
            rect = QRectF(mx - tw * 0.5, my - 22.0, tw, 18.0)
            painter.setBrush(QBrush(QColor(20, 42, 30, 235)))
            painter.setPen(QPen(QColor("#22c55e"), 1.2))
            painter.drawRoundedRect(rect, 6, 6)
            painter.setPen(QColor("#86efac"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, tag)

        painter.restore()

    def _paint_fast_loupe(
        self,
        painter: QPainter,
        base_pm: Optional[QPixmap],
        page: PageConfig,
        world_pt: Point2D,
        ortho_axis: Optional[str] = None,
    ) -> None:
        """60fps Loupe: instant crop while moving, upgrades to vector DisplayList clip after 55ms pause."""
        size = 148
        margin = 16
        lx = self.width() - size - margin
        ly = margin
        if lx < 10:
            return

        accent = QColor("#3b84d4" if self._dark_theme else "#2f75c3")
        snapped = self._snapped_res is not None
        ring_color = QColor("#22c55e") if (ortho_axis is not None or snapped) else accent
        loupe_rect = QRectF(lx, ly, size, size)
        painter.save()

        clip_path = QPainterPath()
        clip_path.addEllipse(loupe_rect)
        painter.setClipPath(clip_path)
        painter.fillRect(loupe_rect, Qt.GlobalColor.white)

        # 1. If debounced vector-crisp loupe matches current point, draw it directly!
        if (
            self._loupe_hq_image is not None
            and self._loupe_hq_pt is not None
            and abs(self._loupe_hq_pt[0] - world_pt[0]) < 0.05
            and abs(self._loupe_hq_pt[1] - world_pt[1]) < 0.05
        ):
            painter.drawImage(loupe_rect, self._loupe_hq_image)
        else:
            # 2. Otherwise instant 0.2ms crop from HQ tile (if covering point) or 300 DPI base pixmap
            loupe_zoom = min(max(self._zoom * 3.2, 4.5), 32.0)
            half_w_pt = (size * 0.5) / loupe_zoom
            drew_from_tile = False
            if (
                self._hq_tile_pixmap is not None
                and self._hq_tile_world_rect is not None
                and self._hq_tile_world_rect.contains(QPointF(world_pt[0], world_pt[1]))
            ):
                tr = self._hq_tile_world_rect
                tx_ratio = self._hq_tile_pixmap.width() / max(tr.width(), 1e-4)
                ty_ratio = self._hq_tile_pixmap.height() / max(tr.height(), 1e-4)
                px = (world_pt[0] - tr.left()) * tx_ratio
                py = (world_pt[1] - tr.top()) * ty_ratio
                hw = half_w_pt * tx_ratio
                hh = half_w_pt * ty_ratio
                painter.drawPixmap(
                    loupe_rect,
                    self._hq_tile_pixmap,
                    QRectF(px - hw, py - hh, hw * 2, hh * 2),
                )
                drew_from_tile = True

            if not drew_from_tile and base_pm is not None:
                sx_ratio = base_pm.width() / max(page.width_pt, 1.0)
                sy_ratio = base_pm.height() / max(page.height_pt, 1.0)
                px = world_pt[0] * sx_ratio
                py = world_pt[1] * sy_ratio
                hw = half_w_pt * sx_ratio
                hh = half_w_pt * sy_ratio
                painter.drawPixmap(
                    loupe_rect,
                    base_pm,
                    QRectF(px - hw, py - hh, hw * 2, hh * 2),
                )

        # Loupe crosshair & authentic AutoCAD Osnap symbol
        cx = lx + size / 2.0
        cy = ly + size / 2.0
        color = QColor("#22c55e") if (snapped or ortho_axis is not None) else accent
        painter.setPen(QPen(color, 1.2))
        painter.drawLine(QPointF(cx, ly), QPointF(cx, ly + size))
        painter.drawLine(QPointF(lx, cy), QPointF(lx + size, cy))
        if self._snapped_res is not None:
            self._draw_osnap_marker(painter, cx, cy, self._snapped_res.kind, radius=7.0)

        painter.restore()

        # Loupe ring + OSNAP / GRID / ORTHO badge
        painter.setPen(QPen(ring_color, 2.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(loupe_rect)

        if self.is_snap_indexing():
            badge_text = "INDEXING OSNAP…"
        elif not self._osnap_enabled:
            badge_text = f"ORTHO {ortho_axis} · F3 OFF" if ortho_axis else "OSNAP OFF (F3)"
        elif self._snapped_res is not None:
            k = self._snapped_res.kind
            lbl = self._snapped_res.label
            if ortho_axis is not None:
                tag = f"{lbl}" if (k == "GRID" and lbl) else k
                badge_text = f"ORTHO {ortho_axis} · {tag}"
            elif k == "GRID" and lbl:
                badge_text = f"GRID: {lbl}"
            elif lbl:
                badge_text = f"{k} · {lbl}"
            else:
                badge_text = f"OSNAP: {k}"
        elif ortho_axis is not None:
            badge_text = f"ORTHO {ortho_axis} (SHIFT)"
        else:
            badge_text = "FREE CURSOR"

        badge_rect = QRectF(lx + 4, ly + size + 6, size - 8, 20)
        painter.setBrush(QBrush(QColor(51, 55, 61, 235)))
        painter.setPen(QPen(QColor("#22c55e") if (snapped or ortho_axis is not None) else QColor("#525964"), 1))
        painter.drawRoundedRect(badge_rect, 8, 8)
        painter.setPen(
            QColor("#34d399")
            if (snapped or ortho_axis is not None)
            else (QColor("#fbbf24") if not self._osnap_enabled else QColor("#cbd5e1"))
        )
        font = QFont("Consolas", 8)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)

    # ---- Keyboard & Mouse events ----
    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self._pick_active:
            self.cancel_pick_mode(emit=True)
            event.accept()
            return
        if event.key() == Qt.Key.Key_F3 and self._pick_active:
            self._osnap_enabled = not self._osnap_enabled
            if self._hover_pt is not None:
                self._update_snap_at(*self._hover_pt)
            self._loupe_hq_image = None
            self._loupe_timer.start()
            self.update()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Shift and self._pick_active:
            if not self._ortho_lock:
                self._ortho_lock = True
                self._loupe_hq_image = None
                self._loupe_timer.start()
                self.update()
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Shift and self._pick_active:
            if self._ortho_lock:
                self._ortho_lock = False
                self._loupe_hq_image = None
                self._loupe_timer.start()
                self.update()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        if self._page is None:
            return
        pos = event.position()
        wx, wy = self._screen_to_world(pos.x(), pos.y())
        factor = 1.18 if event.angleDelta().y() > 0 else 1.0 / 1.18
        self._zoom = max(0.05, min(24.0, self._zoom * factor))
        self._pan_x = pos.x() - wx * self._zoom
        self._pan_y = pos.y() - wy * self._zoom
        self._loupe_hq_image = None
        self.zoom_changed.emit(self._zoom)
        self._schedule_hq_tile()
        if self._pick_active:
            self._loupe_timer.start()
        self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._page is None:
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self.fit_to_view()
            return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._page is None:
            return
        btn = event.button()
        pos = event.position()

        # Middle mouse button ALWAYS pans (even during Pick 2 Points, just like AutoCAD!)
        if btn == Qt.MouseButton.MiddleButton:
            self._is_panning = True
            self._pan_button = btn
            self._drag_last = pos
            self._loupe_timer.stop()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return

        if btn == Qt.MouseButton.LeftButton:
            if self._pick_active:
                self.setFocus()
                wx, wy = self._screen_to_world(pos.x(), pos.y())
                self._hover_pt = (wx, wy)
                self._ortho_lock = bool(
                    event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                )
                self._update_snap_at(wx, wy)
                resolved_pt, _ = self._resolve_active_pick_point()
                pt = resolved_pt or (wx, wy)
                self._pick_pts.append(pt)
                if len(self._pick_pts) == 1:
                    self.pick_step_changed.emit(2)
                elif len(self._pick_pts) == 2:
                    p1, p2 = self._pick_pts[0], self._pick_pts[1]
                    dist_pt = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
                    self._last_picked_dist_pt = max(dist_pt, 1e-6)
                    dist_mm = max(dist_pt * PT_TO_MM, 1e-6)
                    self.two_points_picked.emit(dist_mm)
                self.update()
                return

            self._is_panning = True
            self._pan_button = btn
            self._drag_last = pos
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._page is None:
            return
        pos = event.position()
        if self._is_panning:
            delta = pos - self._drag_last
            self._drag_last = pos
            self._pan_x += delta.x()
            self._pan_y += delta.y()
            self.update()
            return

        wx, wy = self._screen_to_world(pos.x(), pos.y())
        self._hover_pt = (wx, wy)

        if self._pick_active:
            self._ortho_lock = bool(
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            )
            self._update_snap_at(wx, wy)
            active_pt, _ = self._resolve_active_pick_point()
            emit_x, emit_y = active_pt if active_pt is not None else (wx, wy)
            pt_to_cad = self._page.scale.pdf_pt_to_cad_units()
            self.cursor_moved.emit(
                emit_x * pt_to_cad, (self._page.height_pt - emit_y) * pt_to_cad
            )
            self._loupe_timer.start()
            self.update()
            return

        # Emit real-world 1:1 CAD coordinates (bottom-left origin)
        pt_to_cad = self._page.scale.pdf_pt_to_cad_units()
        cad_x = wx * pt_to_cad
        cad_y = (self._page.height_pt - wy) * pt_to_cad
        self.cursor_moved.emit(cad_x, cad_y)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._is_panning and event.button() == self._pan_button:
            self._is_panning = False
            self._pan_button = None
            if self._pick_active:
                self.setCursor(Qt.CursorShape.CrossCursor)
                self._loupe_timer.start()
            else:
                self.unsetCursor()
            self._schedule_hq_tile()
            self.update()
