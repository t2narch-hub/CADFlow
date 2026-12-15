"""Interactive zoomable/pannable PDF vector preview canvas with Highlight/Cleaned modes,
per-tab camera persistence, and Pick 2 Points + Osnap + Magnifier Loupe."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import pymupdf as fitz
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget

from app.core.geometry_utils import Point2D, find_nearest_snap_point
from app.core.hatch_cleaner import clean_single_page_to_bytes
from app.core.pdf_analyzer import extract_page_snap_points
from app.models import PT_TO_MM, PageConfig


@dataclass
class CameraState:
    zoom: float = 1.0
    pan_x: float = 20.0
    pan_y: float = 20.0
    view_mode: str = "highlight"  # "original" | "highlight" | "cleaned"


class PdfPreviewCanvas(QWidget):
    """High-DPI CAD-style PDF canvas supporting Original / Highlight / Cleaned & Pick 2 Points."""

    cursor_moved = Signal(float, float)  # (cad_x, cad_y) in active page's unit
    zoom_changed = Signal(float)  # zoom percentage (1.0 = 100%)
    two_points_picked = Signal(float)  # measured distance in paper mm
    pick_step_changed = Signal(int)  # 0 = inactive, 1 = waiting pt1, 2 = waiting pt2

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(320, 240)

        self._dark_theme: bool = True
        self._page: Optional[PageConfig] = None
        self._view_mode: str = "highlight"

        # Camera in PDF page points (1 pt = 1/72 inch)
        self._zoom: float = 1.0
        self._pan_x: float = 24.0
        self._pan_y: float = 24.0
        self._is_panning: bool = False
        self._drag_last: QPointF = QPointF()

        # Render caches
        self._render_scale: float = 2.0  # crisp high-DPI raster backing
        self._orig_pixmap_cache: Dict[str, QPixmap] = {}
        self._cleaned_pixmap_cache: Dict[str, QPixmap] = {}
        self._snap_cache: Dict[str, List[Point2D]] = {}

        # Pick 2 Points state
        self._pick_active: bool = False
        self._pick_pts: List[Point2D] = []
        self._hover_pt: Optional[Point2D] = None
        self._snapped_pt: Optional[Point2D] = None

    def set_dark_theme(self, dark: bool) -> None:
        self._dark_theme = dark
        self.update()

    def set_page(
        self, page: Optional[PageConfig], camera: Optional[CameraState] = None
    ) -> None:
        self._page = page
        self.cancel_pick_mode(emit=False)
        if page is None:
            self.update()
            return
        self._ensure_original_pixmap(page)
        if camera is not None:
            self._zoom = camera.zoom
            self._pan_x = camera.pan_x
            self._pan_y = camera.pan_y
            self._view_mode = camera.view_mode
            self.zoom_changed.emit(self._zoom)
        else:
            self.fit_to_view()
        self.update()

    def get_camera_state(self) -> CameraState:
        return CameraState(
            zoom=self._zoom,
            pan_x=self._pan_x,
            pan_y=self._pan_y,
            view_mode=self._view_mode,
        )

    def set_view_mode(self, mode: str) -> None:
        self._view_mode = mode
        if mode == "cleaned" and self._page is not None:
            self._ensure_cleaned_pixmap(self._page)
        self.update()

    def invalidate_cleaned_preview(self, page: Optional[PageConfig] = None) -> None:
        target = page or self._page
        if target is None:
            return
        prefix = target.page_id
        for k in list(self._cleaned_pixmap_cache.keys()):
            if k.startswith(prefix):
                del self._cleaned_pixmap_cache[k]
        if self._view_mode == "cleaned" and self._page is not None:
            self._ensure_cleaned_pixmap(self._page)
        self.update()

    def start_pick_mode(self) -> None:
        if self._page is None or self._page.is_scan:
            return
        self._pick_active = True
        self._pick_pts = []
        self._snapped_pt = None
        self.setCursor(Qt.CursorShape.CrossCursor)
        # Ensure vector Osnap points are cached for this page
        if self._page.page_id not in self._snap_cache:
            self._snap_cache[self._page.page_id] = extract_page_snap_points(
                self._page.pdf_path, self._page.page_index
            )
        self.pick_step_changed.emit(1)
        self.update()

    def cancel_pick_mode(self, emit: bool = True) -> None:
        self._pick_active = False
        self._pick_pts = []
        self._snapped_pt = None
        self.unsetCursor()
        if emit:
            self.pick_step_changed.emit(0)
        self.update()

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
        self.zoom_changed.emit(self._zoom)
        self.update()

    def zoom_by(self, factor: float) -> None:
        if self._page is None:
            return
        cx = self.width() * 0.5
        cy = self.height() * 0.5
        wx, wy = self._screen_to_world(cx, cy)
        self._zoom = max(0.05, min(16.0, self._zoom * factor))
        self._pan_x = cx - wx * self._zoom
        self._pan_y = cy - wy * self._zoom
        self.zoom_changed.emit(self._zoom)
        self.update()

    # ---- Coordinate conversion ----
    def _world_to_screen(self, wx: float, wy: float) -> Tuple[float, float]:
        return (wx * self._zoom + self._pan_x, wy * self._zoom + self._pan_y)

    def _screen_to_world(self, sx: float, sy: float) -> Tuple[float, float]:
        return ((sx - self._pan_x) / self._zoom, (sy - self._pan_y) / self._zoom)

    # ---- PyMuPDF Rendering ----
    def _render_fitz_page(self, page: fitz.Page) -> QPixmap:
        # Cap maximum pixel dimension to ~3200px so huge A0 sheets stay fast and crisp
        max_dim = max(page.rect.width, page.rect.height, 1.0)
        scale = min(self._render_scale, 3200.0 / max_dim)
        scale = max(scale, 0.75)
        mat = fitz.Matrix(scale, scale)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        qimg = QImage(
            pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888
        ).copy()
        return QPixmap.fromImage(qimg)

    def _ensure_original_pixmap(self, page_cfg: PageConfig) -> Optional[QPixmap]:
        key = page_cfg.page_id
        if key in self._orig_pixmap_cache:
            return self._orig_pixmap_cache[key]
        doc = fitz.open(page_cfg.pdf_path)
        try:
            pm = self._render_fitz_page(doc[page_cfg.page_index])
            self._orig_pixmap_cache[key] = pm
            return pm
        finally:
            doc.close()

    def _cleaned_cache_key(self, page_cfg: PageConfig) -> str:
        h = page_cfg.hatch
        kept = ",".join(sorted(h.kept_color_hexes))
        return (
            f"{page_cfg.page_id}|{h.enabled}|{h.min_area_mm2:.2f}|{h.keep_outlines}|"
            f"{h.remove_shading}|{h.remove_semi_transparent}|{h.remove_raster_images}|{kept}"
        )

    def _ensure_cleaned_pixmap(self, page_cfg: PageConfig) -> Optional[QPixmap]:
        key = self._cleaned_cache_key(page_cfg)
        if key in self._cleaned_pixmap_cache:
            return self._cleaned_pixmap_cache[key]
        pdf_bytes = clean_single_page_to_bytes(
            page_cfg.pdf_path, page_cfg.page_index, page_cfg.hatch
        )
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            pm = self._render_fitz_page(doc[0])
            # Limit cache size
            if len(self._cleaned_pixmap_cache) > 12:
                self._cleaned_pixmap_cache.clear()
            self._cleaned_pixmap_cache[key] = pm
            return pm
        finally:
            doc.close()

    # ---- Painting ----
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        bg_color = QColor("#0a0d14") if self._dark_theme else QColor("#edf1f7")
        dot_color = QColor("#1e293b") if self._dark_theme else QColor("#cbd5e1")
        painter.fillRect(self.rect(), bg_color)

        # Subtle studio dot grid
        painter.setPen(QPen(dot_color, 1))
        step = 24
        for x in range(12, self.width(), step):
            for y in range(12, self.height(), step):
                painter.drawPoint(x, y)

        if self._page is None:
            painter.end()
            return

        page = self._page
        if self._view_mode == "cleaned":
            pm = self._ensure_cleaned_pixmap(page)
        else:
            pm = self._ensure_original_pixmap(page)

        sheet_rect = QRectF(
            self._pan_x,
            self._pan_y,
            page.width_pt * self._zoom,
            page.height_pt * self._zoom,
        )

        # Drop shadow & crisp paper frame
        shadow_rect = sheet_rect.adjusted(4, 6, 4, 6)
        painter.fillRect(shadow_rect, QColor(0, 0, 0, 90 if self._dark_theme else 35))
        painter.fillRect(sheet_rect, Qt.GlobalColor.white)

        if pm is not None:
            painter.drawPixmap(sheet_rect, pm, QRectF(pm.rect()))

        painter.setPen(QPen(QColor("#334155" if self._dark_theme else "#cbd5e1"), 1))
        painter.drawRect(sheet_rect)

        # Highlight Removed Overlay
        if self._view_mode == "highlight" and page.hatch.enabled and not page.is_scan:
            fill_brush = QBrush(QColor(244, 63, 94, 92))
            border_pen = QPen(QColor(225, 29, 72, 210), 1.2, Qt.PenStyle.DashLine)
            painter.setBrush(fill_brush)
            painter.setPen(border_pen)
            for item in page.solid_fills:
                if page.hatch.should_remove_fill(
                    area_mm2=item.area_mm2,
                    min_dim_mm=item.min_dim_mm,
                    color_hex=item.color_hex,
                    is_white=item.is_white,
                    is_semi_transparent=item.is_semi_transparent,
                    for_dxf=False,
                ):
                    x0, y0, x1, y1 = item.rect_pt
                    sx0, sy0 = self._world_to_screen(x0, y0)
                    sx1, sy1 = self._world_to_screen(x1, y1)
                    painter.drawRect(QRectF(sx0, sy0, max(sx1 - sx0, 2.0), max(sy1 - sy0, 2.0)))

        # Pick 2 Points overlay + Osnap + Loupe
        if self._pick_active:
            active_pt = self._snapped_pt or self._hover_pt
            if self._pick_pts and active_pt is not None:
                p1x, p1y = self._world_to_screen(*self._pick_pts[0])
                p2x, p2y = self._world_to_screen(*active_pt)
                pen = QPen(QColor("#6366f1"), 2.0, Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.drawLine(QPointF(p1x, p1y), QPointF(p2x, p2y))

                # Point 1 marker
                painter.setBrush(QBrush(QColor("#6366f1")))
                painter.setPen(QPen(Qt.GlobalColor.white, 1.5))
                painter.drawEllipse(QPointF(p1x, p1y), 5.0, 5.0)

            if active_pt is not None:
                ax, ay = self._world_to_screen(*active_pt)
                # Full-canvas crosshair
                cross_pen = QPen(QColor(99, 102, 241, 120), 1.0)
                painter.setPen(cross_pen)
                painter.drawLine(QPointF(ax, 0), QPointF(ax, self.height()))
                painter.drawLine(QPointF(0, ay), QPointF(self.width(), ay))

                # Green Osnap square
                if self._snapped_pt is not None:
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.setPen(QPen(QColor("#22c55e"), 2.2))
                    painter.drawRect(QRectF(ax - 7, ay - 7, 14, 14))

                # Floating Circular Magnifier Loupe (top-right)
                if pm is not None:
                    self._paint_loupe(painter, pm, page, active_pt)

        painter.end()

    def _paint_loupe(
        self,
        painter: QPainter,
        pm: QPixmap,
        page: PageConfig,
        world_pt: Point2D,
    ) -> None:
        size = 136
        margin = 16
        lx = self.width() - size - margin
        ly = margin
        if lx < 10:
            return

        loupe_rect = QRectF(lx, ly, size, size)
        painter.save()

        clip_path = QPainterPath()
        clip_path.addEllipse(loupe_rect)
        painter.setClipPath(clip_path)
        painter.fillRect(loupe_rect, Qt.GlobalColor.white)

        # Sample source region from pixmap around world_pt
        sx_ratio = pm.width() / max(page.width_pt, 1.0)
        sy_ratio = pm.height() / max(page.height_pt, 1.0)
        px = world_pt[0] * sx_ratio
        py = world_pt[1] * sy_ratio
        half_src = 38.0
        src_rect = QRectF(px - half_src, py - half_src, half_src * 2, half_src * 2)
        painter.drawPixmap(loupe_rect, pm, src_rect)

        # Loupe crosshair & Osnap square
        cx = lx + size / 2.0
        cy = ly + size / 2.0
        color = QColor("#22c55e") if self._snapped_pt is not None else QColor("#6366f1")
        painter.setPen(QPen(color, 1.2))
        painter.drawLine(QPointF(cx, ly), QPointF(cx, ly + size))
        painter.drawLine(QPointF(lx, cy), QPointF(lx + size, cy))
        if self._snapped_pt is not None:
            painter.setPen(QPen(QColor("#22c55e"), 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(cx - 7, cy - 7, 14, 14))

        painter.restore()

        # Loupe circular border + OSNAP badge
        painter.setPen(QPen(QColor("#6366f1"), 2.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(loupe_rect)

        badge_text = "OSNAP: ENDPOINT" if self._snapped_pt is not None else "FREE CURSOR"
        badge_rect = QRectF(lx + 8, ly + size + 6, size - 16, 20)
        painter.setBrush(QBrush(QColor(17, 22, 34, 220)))
        painter.setPen(QPen(QColor("#263047"), 1))
        painter.drawRoundedRect(badge_rect, 8, 8)
        painter.setPen(QColor("#22c55e") if self._snapped_pt is not None else QColor("#94a3b8"))
        font = QFont("Consolas", 8)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)

    # ---- Mouse events ----
    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        if self._page is None:
            return
        pos = event.position()
        wx, wy = self._screen_to_world(pos.x(), pos.y())
        factor = 1.15 if event.angleDelta().y() > 0 else 1.0 / 1.15
        self._zoom = max(0.05, min(16.0, self._zoom * factor))
        self._pan_x = pos.x() - wx * self._zoom
        self._pan_y = pos.y() - wy * self._zoom
        self.zoom_changed.emit(self._zoom)
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._page is None:
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._pick_active:
                pt = self._snapped_pt or self._screen_to_world(pos.x(), pos.y())
                self._pick_pts.append(pt)
                if len(self._pick_pts) == 1:
                    self.pick_step_changed.emit(2)
                elif len(self._pick_pts) == 2:
                    p1, p2 = self._pick_pts[0], self._pick_pts[1]
                    dist_pt = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
                    dist_mm = max(dist_pt * PT_TO_MM, 0.01)
                    self.two_points_picked.emit(dist_mm)
                self.update()
                return

            self._is_panning = True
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

        # Emit real-world 1:1 CAD coordinates (bottom-left origin)
        pt_to_cad = self._page.scale.pdf_pt_to_cad_units()
        cad_x = wx * pt_to_cad
        cad_y = (self._page.height_pt - wy) * pt_to_cad
        self.cursor_moved.emit(cad_x, cad_y)

        if self._pick_active:
            snap_pts = self._snap_cache.get(self._page.page_id, [])
            max_r_pt = 14.0 / max(self._zoom, 0.05)
            self._snapped_pt = find_nearest_snap_point((wx, wy), snap_pts, max_r_pt)
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._is_panning:
            self._is_panning = False
            self.unsetCursor()
