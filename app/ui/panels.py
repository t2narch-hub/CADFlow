"""Left Files/Pages Sidebar, Right Inspector Panel, and Pick 2 Points Calibration Dialog."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

from PySide6.QtCore import QEvent, QModelIndex, QPointF, QRect, QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolTip,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.i18n import tr
from app.models import (
    PT_TO_MM,
    STANDARD_SCALES,
    ExportOptions,
    PageConfig,
)


class PickScaleDialog(QDialog):
    """Modal dialog shown after picking 2 points on the PDF canvas."""

    def __init__(
        self,
        paper_dist_mm: float,
        unit: str,
        current_scale: float,
        lang: str,
        paper_dist_pt: Optional[float] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._paper_mm = max(paper_dist_mm, 1e-6)
        self._paper_pt = (
            max(paper_dist_pt, 1e-6)
            if paper_dist_pt is not None and paper_dist_pt > 0.0
            else self._paper_mm / PT_TO_MM
        )
        self._unit = unit
        self._lang = lang
        self.calculated_scale: Optional[float] = None
        self.exact_pt_to_mm: Optional[float] = None
        self.repick_requested: bool = False

        self.setWindowTitle(tr(lang, "pick_modal_title"))
        self.setMinimumWidth(340)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(16, 16, 16, 16)

        row_paper = QHBoxLayout()
        lbl_p = QLabel(tr(lang, "measured_paper"))
        lbl_p.setObjectName("mutedLabel")
        val_p = QLabel(f"{self._paper_mm:.4f} mm")
        val_p.setStyleSheet("font-family: Consolas, monospace; font-weight: 600;")
        row_paper.addWidget(lbl_p)
        row_paper.addStretch()
        row_paper.addWidget(val_p)
        layout.addLayout(row_paper)

        lbl_real = QLabel(tr(lang, "enter_real_dist", unit=unit))
        layout.addWidget(lbl_real)

        self.spin_real = QDoubleSpinBox()
        self.spin_real.setRange(0.001, 10_000_000.0)
        self.spin_real.setDecimals(3 if unit == "m" else 1)
        est_mm = self._paper_mm * current_scale
        self.spin_real.setValue(round(est_mm / 1000.0, 3) if unit == "m" else round(est_mm, 1))
        self.spin_real.valueChanged.connect(self._update_preview)
        layout.addWidget(self.spin_real)

        self.lbl_preview = QLabel("")
        self.lbl_preview.setObjectName("mutedLabel")
        self.lbl_preview.setStyleSheet("font-family: Consolas, monospace; padding: 6px;")
        layout.addWidget(self.lbl_preview)

        btn_row = QHBoxLayout()
        btn_repick = QPushButton(tr(lang, "repick"))
        btn_repick.clicked.connect(self._on_repick)
        self.btn_nearest = QPushButton("")
        self.btn_nearest.clicked.connect(self._on_apply_nearest)
        btn_apply = QPushButton(tr(lang, "apply_scale"))
        btn_apply.setObjectName("primaryBtn")
        btn_apply.clicked.connect(self._on_apply)
        btn_row.addWidget(btn_repick)
        btn_row.addStretch()
        btn_row.addWidget(self.btn_nearest)
        btn_row.addWidget(btn_apply)
        layout.addLayout(btn_row)

        self._nearest_std: float = 100.0
        self._update_preview()

    def _real_mm(self) -> float:
        val = self.spin_real.value()
        return val * 1000.0 if self._unit == "m" else val

    def _compute_ratio(self) -> float:
        return max(self._real_mm() / self._paper_mm, 0.01)

    def _update_preview(self) -> None:
        ratio = self._compute_ratio()
        nearest = min(STANDARD_SCALES, key=lambda s: abs(s - ratio))
        self._nearest_std = nearest
        self.lbl_preview.setText(
            tr(self._lang, "calc_preview", ratio=ratio, nearest=int(nearest))
        )
        self.btn_nearest.setText(
            tr(self._lang, "use_nearest_scale", nearest=int(nearest))
        )

    def _on_repick(self) -> None:
        self.repick_requested = True
        self.reject()

    def _on_apply_nearest(self) -> None:
        self.calculated_scale = float(self._nearest_std)
        self.exact_pt_to_mm = None
        self.accept()

    def _on_apply(self) -> None:
        # Preserve FULL IEEE-754 float64 precision (never round to 4 decimals!) so
        # entering 9000 exports exact 9000.000000 mm in AutoCAD and Revit.
        real_mm = self._real_mm()
        self.exact_pt_to_mm = real_mm / self._paper_pt
        self.calculated_scale = self.exact_pt_to_mm / PT_TO_MM
        self.accept()


class GridAutoScaleDialog(QDialog):
    """Confirmation modal showing detected Construction Grids & matched bay scales."""

    def __init__(
        self,
        result,
        lang: str = "en",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._lang = lang
        self._result = result
        self.selected_scale: Optional[float] = None
        self.selected_exact_pt_to_mm: Optional[float] = None
        self.pick_2_points_requested: bool = False

        self.setWindowTitle(tr(lang, "grid_dlg_title"))
        self.setMinimumWidth(440)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.setContentsMargins(18, 16, 18, 16)

        has_scale = result.recommended_scale is not None and result.consensus_bays > 0
        if has_scale:
            ratio = float(result.recommended_scale)
            exact_pt_mm = (
                float(result.recommended_pt_to_mm)
                if getattr(result, "recommended_pt_to_mm", None)
                else ratio * PT_TO_MM
            )
            nearest = float(result.nearest_standard_scale or ratio)
            lbl_sum = QLabel(
                tr(
                    lang,
                    "grid_dlg_summary",
                    grids=len(result.grids),
                    matched=result.consensus_bays,
                    total=max(result.total_adjacent_bays, result.consensus_bays),
                )
            )
            lbl_sum.setWordWrap(True)
            lbl_sum.setStyleSheet("font-weight: 600;")
            lay.addWidget(lbl_sum)

            # Show matched bays cleanly in a compact monospace box
            lines: List[str] = []
            for bay in result.bays[:6]:
                lines.append(
                    f"  {bay.grid_a} ↔ {bay.grid_b}   |   {bay.raw_text} ({bay.dim_value_mm:.0f} mm)"
                    f"   |   {bay.paper_dist_mm:.2f} mm  →  1 : {bay.implied_scale:.2f}"
                )
            if len(result.bays) > 6:
                lines.append(f"  … +{len(result.bays) - 6} more")
            bay_box = QLabel("\n".join(lines))
            bay_box.setObjectName("monoValue")
            bay_box.setWordWrap(False)
            bay_box.setStyleSheet(
                "font-family: Consolas, monospace; font-size: 11px; "
                "padding: 8px 10px; border-radius: 6px; background: rgba(127,127,127,0.10);"
            )
            lay.addWidget(bay_box)

            note_txt = (
                tr(lang, "grid_dlg_fit_note")
                if result.is_fit_to_page
                else tr(
                    lang,
                    "grid_dlg_std_note",
                    nearest=int(round(nearest)),
                    conf=int(round(result.confidence * 100)),
                )
            )
            lbl_note = QLabel(note_txt)
            lbl_note.setObjectName("mutedLabel")
            lbl_note.setWordWrap(True)
            lay.addWidget(lbl_note)

            btn_row = QHBoxLayout()
            btn_pick = QPushButton(tr(lang, "grid_dlg_pick_btn"))
            btn_pick.clicked.connect(self._on_pick_instead)
            btn_row.addWidget(btn_pick)
            btn_row.addStretch()

            btn_std = QPushButton(
                tr(lang, "use_nearest_scale", nearest=int(round(nearest)))
            )
            btn_std.clicked.connect(lambda: self._accept_scale(nearest, None))

            btn_exact = QPushButton(
                f"{tr(lang, 'apply_scale')} (1:{ratio:.4f})"
            )
            btn_exact.clicked.connect(lambda: self._accept_scale(ratio, exact_pt_mm))

            # Always highlight Exact ratio as primary when PDF coordinates deviate even slightly
            if result.is_fit_to_page or abs(ratio - nearest) > 1e-4:
                btn_exact.setObjectName("primaryBtn")
                btn_row.addWidget(btn_std)
                btn_row.addWidget(btn_exact)
            else:
                btn_std.setObjectName("primaryBtn")
                btn_row.addWidget(btn_exact)
                btn_row.addWidget(btn_std)
            lay.addLayout(btn_row)
        else:
            msg = (
                tr(lang, "grid_dlg_no_dim", grids=len(result.grids))
                if result.grids
                else tr(lang, "grid_dlg_no_grid")
            )
            lbl_msg = QLabel(msg)
            lbl_msg.setWordWrap(True)
            lbl_msg.setStyleSheet("font-weight: 600;")
            lay.addWidget(lbl_msg)

            lbl_tip = QLabel(tr(lang, "grid_dlg_pick_tip"))
            lbl_tip.setObjectName("mutedLabel")
            lbl_tip.setWordWrap(True)
            lay.addWidget(lbl_tip)

            btn_row = QHBoxLayout()
            btn_row.addStretch()
            btn_cancel = QPushButton(tr(lang, "task_cancel"))
            btn_cancel.clicked.connect(self.reject)
            btn_pick = QPushButton(tr(lang, "grid_dlg_pick_btn"))
            btn_pick.setObjectName("primaryBtn")
            btn_pick.clicked.connect(self._on_pick_instead)
            btn_row.addWidget(btn_cancel)
            btn_row.addWidget(btn_pick)
            lay.addLayout(btn_row)

    def _accept_scale(
        self, scale: float, exact_pt_to_mm: Optional[float]
    ) -> None:
        self.selected_scale = float(scale)
        self.selected_exact_pt_to_mm = exact_pt_to_mm
        self.accept()

    def _on_pick_instead(self) -> None:
        self.pick_2_points_requested = True
        self.reject()


_ROLE_PAGE_ID = Qt.ItemDataRole.UserRole
_ROLE_PDF_PATH = Qt.ItemDataRole.UserRole + 1
_ROLE_IS_FILE_HEADER = Qt.ItemDataRole.UserRole + 2
_ROLE_SHOW_PAGE_CLOSE = Qt.ItemDataRole.UserRole + 3


def _is_dark_widget(widget: Optional[QWidget]) -> bool:
    if widget is None:
        return False
    return widget.palette().color(QPalette.ColorRole.Window).lightness() < 128


def _paint_close_glyph(
    painter: QPainter,
    rect: QRectF,
    *,
    dark: bool,
    hovered: bool,
    pressed: bool,
    paint_pill: bool = False,
) -> None:
    """Paint the unified 20x20 rounded close pill + mathematically centered vector ✕."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    if paint_pill and (hovered or pressed):
        if pressed:
            bg = QColor("#dc2626")
            bd = QColor("#dc2626")
        elif dark:
            bg = QColor(239, 68, 68, 56)
            bd = QColor(248, 113, 113, 140)
        else:
            bg = QColor("#fee2e2")
            bd = QColor("#fca5a5")
        painter.setBrush(bg)
        painter.setPen(QPen(bd, 1.0))
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 6.0, 6.0)

    if pressed:
        stroke = QColor("#ffffff")
    elif hovered:
        stroke = QColor("#f87171") if dark else QColor("#dc2626")
    else:
        stroke = QColor("#b8c0cc") if dark else QColor("#647082")

    pen = QPen(stroke, 1.75)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    cx = rect.center().x()
    cy = rect.center().y()
    r = 3.6
    painter.drawLine(QPointF(cx - r, cy - r), QPointF(cx + r, cy + r))
    painter.drawLine(QPointF(cx + r, cy - r), QPointF(cx - r, cy + r))
    painter.restore()


class CloseIconButton(QPushButton):
    """Crisp 20x20 vector ✕ button shared identically by top tabs and sidebar file rows."""

    def __init__(
        self, object_name: str = "sidebarCloseBtn", parent: Optional[QWidget] = None
    ) -> None:
        super().__init__("", parent)
        self.setObjectName(object_name)
        self.setFixedSize(20, 20)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        _paint_close_glyph(
            painter,
            QRectF(self.rect()),
            dark=_is_dark_widget(self),
            hovered=self.underMouse(),
            pressed=self.isDown(),
            paint_pill=False,  # QSS paints the exact rounded hover/pressed pill
        )


class _SidebarTreeDelegate(QStyledItemDelegate):
    """Single-column delegate: paints seamless rounded file-header pills and synchronized
    20x20 red-hover vector ✕ close buttons on both PDF file rows and multi-page rows."""

    def __init__(self, tree: QTreeWidget) -> None:
        super().__init__(tree)
        self._tree = tree
        self.hovered_close_index: Optional[QModelIndex] = None
        self.pressed_close_index: Optional[QModelIndex] = None

    @staticmethod
    def close_button_rect(item_rect: QRect) -> QRect:
        size = 20
        x = item_rect.right() - size - 6
        y = item_rect.y() + (item_rect.height() - size) // 2
        return QRect(x, y, size, size)

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex
    ) -> QSize:
        if index.data(_ROLE_IS_FILE_HEADER):
            return QSize(option.rect.width(), 34)
        base = super().sizeHint(option, index)
        return QSize(base.width(), max(base.height(), 28))

    def paint(
        self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex
    ) -> None:
        dark = _is_dark_widget(self._tree)
        hovered_close = (
            self.hovered_close_index is not None and self.hovered_close_index == index
        )
        pressed_close = (
            self.pressed_close_index is not None and self.pressed_close_index == index
        )

        if index.data(_ROLE_IS_FILE_HEADER):
            # Paint one unified full-width rounded pill (no setItemWidget clipping!)
            pill_rect = QRectF(option.rect).adjusted(2.0, 2.0, -2.0, -2.0)
            close_rect = self.close_button_rect(option.rect)

            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            bg = QColor("#454b54") if dark else QColor("#eceff4")
            fg = QColor("#f3f5f8") if dark else QColor("#181c24")
            painter.setBrush(bg)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(pill_rect, 8.0, 8.0)

            font = painter.font()
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(fg)
            text_left = int(pill_rect.left()) + 10
            text_right = close_rect.left() - 6
            text_rect = QRect(
                text_left,
                int(pill_rect.top()),
                max(16, text_right - text_left),
                int(pill_rect.height()),
            )
            title = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
            elided = painter.fontMetrics().elidedText(
                title, Qt.TextElideMode.ElideRight, text_rect.width()
            )
            painter.drawText(
                text_rect,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                elided,
            )
            painter.restore()

            _paint_close_glyph(
                painter,
                QRectF(close_rect),
                dark=dark,
                hovered=hovered_close,
                pressed=pressed_close,
                paint_pill=True,
            )
            return

        if not index.data(_ROLE_SHOW_PAGE_CLOSE):
            super().paint(painter, option, index)
            return

        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        close_rect = self.close_button_rect(opt.rect)

        # Elide text cleanly before the right-pinned 20x20 close button
        widget = opt.widget
        style = widget.style() if widget is not None else self._tree.style()
        text_rect = style.subElementRect(
            QStyle.SubElement.SE_ItemViewItemText, opt, widget
        )
        avail_w = max(16, close_rect.left() - text_rect.left() - 6)
        opt.text = opt.fontMetrics.elidedText(
            opt.text, Qt.TextElideMode.ElideRight, avail_w
        )
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)

        _paint_close_glyph(
            painter,
            QRectF(close_rect),
            dark=dark,
            hovered=hovered_close,
            pressed=pressed_close,
            paint_pill=True,
        )


class FilesPagesPanel(QFrame):
    """Left sidebar showing loaded PDFs, pages, scan badges, checkboxes, and full-close buttons."""

    page_clicked = Signal(str)  # page_id
    selection_changed = Signal()
    file_close_requested = Signal(str)  # pdf_path — completely remove PDF & purge RAM cache
    page_close_requested = Signal(str)  # page_id — completely remove page & purge RAM cache
    close_all_requested = Signal()  # completely remove all PDFs & purge all RAM caches

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("leftSidebar")
        self.setMinimumWidth(210)
        self.setMaximumWidth(640)

        self._lang = "en"
        self._pages: List[PageConfig] = []
        self._pages_by_id: Dict[str, PageConfig] = {}
        self._items_by_id: Dict[str, QTreeWidgetItem] = {}
        self._structure_key: Tuple[str, ...] = ()
        self._building = False
        self._suppress_click_pid: Optional[str] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        # Header
        hdr = QHBoxLayout()
        self.lbl_title = QLabel()
        self.lbl_title.setObjectName("sectionTitle")
        self.lbl_count = QLabel("0 / 0")
        self.lbl_count.setObjectName("mutedLabel")
        hdr.addWidget(self.lbl_title)
        hdr.addStretch()
        hdr.addWidget(self.lbl_count)
        layout.addLayout(hdr)

        # Unified single-column tree (no split-pill seam, no clipping)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(1)
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(12)
        self.tree.setRootIsDecorated(False)
        self.tree.setItemsExpandable(False)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.setMouseTracking(True)
        self.tree.viewport().setMouseTracking(True)
        self._delegate = _SidebarTreeDelegate(self.tree)
        self.tree.setItemDelegate(self._delegate)
        self.tree.viewport().installEventFilter(self)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._on_context_menu)
        self.tree.itemClicked.connect(self._on_item_clicked)
        self.tree.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.tree, 1)

        # Bottom Quick Select All / Unselect All buttons
        sel_row = QHBoxLayout()
        sel_row.setSpacing(6)
        self.btn_all = QPushButton()
        self.btn_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_all.clicked.connect(lambda: self._set_all_selected(True))
        self.btn_none = QPushButton()
        self.btn_none.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_none.clicked.connect(lambda: self._set_all_selected(False))
        sel_row.addWidget(self.btn_all, 1)
        sel_row.addWidget(self.btn_none, 1)
        layout.addLayout(sel_row)

        # Close All & Free Cache button (completely unloads all PDFs + clears RAM)
        self.btn_close_all = QPushButton()
        self.btn_close_all.setObjectName("dangerGhostBtn")
        self.btn_close_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close_all.setEnabled(False)
        self.btn_close_all.clicked.connect(self.close_all_requested.emit)
        layout.addWidget(self.btn_close_all)

        # Drop hint footer
        self.lbl_drop = QLabel()
        self.lbl_drop.setObjectName("dropZoneLabel")
        self.lbl_drop.setWordWrap(True)
        self.lbl_drop.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.lbl_drop)

        self.retranslate("en")

    def retranslate(self, lang: str) -> None:
        self._lang = lang
        self.lbl_title.setText(tr(lang, "files_pages"))
        self.btn_all.setText(tr(lang, "select_all"))
        self.btn_none.setText(tr(lang, "select_none"))
        self.btn_close_all.setText(tr(lang, "close_all_files"))
        self.btn_close_all.setToolTip(tr(lang, "close_all_tip"))
        self.lbl_drop.setText(tr(lang, "drop_hint"))

    @staticmethod
    def _format_page_label(p: PageConfig, open_tab_ids: Set[str]) -> str:
        dot = "● " if p.page_id in open_tab_ids else ""
        scan_tag = "  ⚠ SCAN" if p.is_scan else f"  1:{p.scale.scale_denominator:g}"
        return (
            f"{dot}P{p.page_index + 1} · {p.sheet_name} "
            f"({p.width_mm:.0f}×{p.height_mm:.0f}){scan_tag}"
        )

    def _hit_close_index(self, pos) -> Optional[QModelIndex]:
        idx = self.tree.indexAt(pos)
        if not idx.isValid():
            return None
        if not (idx.data(_ROLE_IS_FILE_HEADER) or idx.data(_ROLE_SHOW_PAGE_CLOSE)):
            return None
        rect = self.tree.visualRect(idx)
        if self._delegate.close_button_rect(rect).contains(pos):
            return idx
        return None

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.tree.viewport():
            etype = event.type()
            if etype == QEvent.Type.MouseMove:
                pos = event.position().toPoint()
                hit = self._hit_close_index(pos)
                if hit != self._delegate.hovered_close_index:
                    self._delegate.hovered_close_index = hit
                    self.tree.viewport().setCursor(
                        Qt.CursorShape.PointingHandCursor
                        if hit is not None
                        else Qt.CursorShape.ArrowCursor
                    )
                    self.tree.viewport().update()
                return False
            if etype == QEvent.Type.Leave:
                if (
                    self._delegate.hovered_close_index is not None
                    or self._delegate.pressed_close_index is not None
                ):
                    self._delegate.hovered_close_index = None
                    self._delegate.pressed_close_index = None
                    self.tree.viewport().setCursor(Qt.CursorShape.ArrowCursor)
                    self.tree.viewport().update()
                return False
            if etype == QEvent.Type.ToolTip:
                pos = event.pos()
                hit = self._hit_close_index(pos)
                if hit is not None:
                    tip_key = (
                        "close_file_tip"
                        if hit.data(_ROLE_IS_FILE_HEADER)
                        else "close_page_tip"
                    )
                    QToolTip.showText(
                        event.globalPos(),
                        tr(self._lang, tip_key),
                        self.tree.viewport(),
                    )
                    return True
                return False
            if (
                etype == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                pos = event.position().toPoint()
                hit = self._hit_close_index(pos)
                if hit is not None:
                    self._delegate.pressed_close_index = hit
                    self.tree.viewport().update()
                    return True  # Consume so item isn't selected/toggled
            if (
                etype == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton
            ):
                pressed = self._delegate.pressed_close_index
                if pressed is not None:
                    self._delegate.pressed_close_index = None
                    self._delegate.hovered_close_index = None
                    self.tree.viewport().setCursor(Qt.CursorShape.ArrowCursor)
                    self.tree.viewport().update()
                    pos = event.position().toPoint()
                    hit = self._hit_close_index(pos)
                    if hit is not None and hit == pressed:
                        if hit.data(_ROLE_IS_FILE_HEADER):
                            pdf_path = hit.data(_ROLE_PDF_PATH)
                            if pdf_path:
                                QTimer.singleShot(
                                    0,
                                    lambda f_path=pdf_path: self.file_close_requested.emit(
                                        f_path
                                    ),
                                )
                        else:
                            pid = hit.data(_ROLE_PAGE_ID)
                            if pid:
                                QTimer.singleShot(
                                    0, lambda p_id=pid: self.page_close_requested.emit(p_id)
                                )
                    return True
        return super().eventFilter(obj, event)

    def _update_count_label(self) -> None:
        selected_count = sum(1 for p in self._pages if p.selected)
        self.lbl_count.setText(f"{selected_count} / {len(self._pages)}")
        has_pages = len(self._pages) > 0
        self.btn_close_all.setEnabled(has_pages)
        self.btn_all.setEnabled(has_pages)
        self.btn_none.setEnabled(has_pages)

    def rebuild(
        self,
        pages: Sequence[PageConfig],
        active_page_id: Optional[str],
        open_tab_ids: Set[str],
    ) -> None:
        """Sync sidebar tree with current pages.

        Updates existing QTreeWidgetItems in-place whenever the loaded page list is unchanged,
        completely preventing Qt use-after-free crashes when called during itemChanged/itemClicked.
        """
        self._pages = list(pages)
        self._pages_by_id = {p.page_id: p for p in self._pages}
        new_key = tuple(p.page_id for p in self._pages)

        self._building = True
        self.tree.blockSignals(True)
        try:
            self._update_count_label()

            if new_key != self._structure_key:
                # Loaded file/page set changed: build tree structure fresh
                self._delegate.hovered_close_index = None
                self._delegate.pressed_close_index = None
                self.tree.clear()
                self._items_by_id.clear()
                self._structure_key = new_key

                grouped: Dict[str, List[PageConfig]] = {}
                for p in self._pages:
                    grouped.setdefault(p.pdf_path, []).append(p)

                for pdf_path, file_pages in grouped.items():
                    file_item = QTreeWidgetItem([Path(pdf_path).name])
                    file_item.setData(0, _ROLE_PDF_PATH, pdf_path)
                    file_item.setData(0, _ROLE_IS_FILE_HEADER, True)
                    file_item.setToolTip(0, pdf_path)
                    file_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    self.tree.addTopLevelItem(file_item)

                    multi_page_file = len(file_pages) > 1
                    for p in file_pages:
                        lbl = self._format_page_label(p, open_tab_ids)
                        child = QTreeWidgetItem([lbl])
                        child.setData(0, _ROLE_PAGE_ID, p.page_id)
                        child.setData(0, _ROLE_PDF_PATH, pdf_path)
                        child.setData(0, _ROLE_SHOW_PAGE_CLOSE, multi_page_file)
                        child.setToolTip(0, f"{Path(pdf_path).name} — {lbl}")
                        child.setFlags(
                            Qt.ItemFlag.ItemIsEnabled
                            | Qt.ItemFlag.ItemIsSelectable
                            | Qt.ItemFlag.ItemIsUserCheckable
                        )
                        child.setCheckState(
                            0, Qt.CheckState.Checked if p.selected else Qt.CheckState.Unchecked
                        )
                        file_item.addChild(child)
                        self._items_by_id[p.page_id] = child
                        child.setSelected(p.page_id == active_page_id)

                    file_item.setExpanded(True)
            else:
                # Safe O(N) in-place update: never destroys QTreeWidgetItem pointers!
                for p in self._pages:
                    child = self._items_by_id.get(p.page_id)
                    if child is None:
                        continue
                    new_label = self._format_page_label(p, open_tab_ids)
                    if child.text(0) != new_label:
                        child.setText(0, new_label)
                        child.setToolTip(0, f"{Path(p.pdf_path).name} — {new_label}")
                    want_state = (
                        Qt.CheckState.Checked if p.selected else Qt.CheckState.Unchecked
                    )
                    if child.checkState(0) != want_state:
                        child.setCheckState(0, want_state)
                    want_sel = p.page_id == active_page_id
                    if child.isSelected() != want_sel:
                        child.setSelected(want_sel)
        finally:
            self.tree.blockSignals(False)
            self._building = False

    def _on_context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        pid = item.data(0, _ROLE_PAGE_ID)
        pdf_path = item.data(0, _ROLE_PDF_PATH)
        menu = QMenu(self)
        if pid:
            act_pg = menu.addAction(tr(self._lang, "close_page_tip"))
            act_pg.triggered.connect(
                lambda _=False, p_id=pid: QTimer.singleShot(
                    0, lambda: self.page_close_requested.emit(p_id)
                )
            )
        if pdf_path:
            act_file = menu.addAction(tr(self._lang, "close_file_tip"))
            act_file.triggered.connect(
                lambda _=False, f_path=pdf_path: QTimer.singleShot(
                    0, lambda: self.file_close_requested.emit(f_path)
                )
            )
        if not menu.isEmpty():
            menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _set_all_selected(self, value: bool) -> None:
        self._building = True
        self.tree.blockSignals(True)
        try:
            for p in self._pages:
                p.selected = (value and not p.is_scan) if value else False
                child = self._items_by_id.get(p.page_id)
                if child is not None:
                    child.setCheckState(
                        0, Qt.CheckState.Checked if p.selected else Qt.CheckState.Unchecked
                    )
            self._update_count_label()
        finally:
            self.tree.blockSignals(False)
            self._building = False
        self.selection_changed.emit()

    def _clear_suppressed_click(self) -> None:
        self._suppress_click_pid = None

    def _on_item_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        pid = item.data(0, _ROLE_PAGE_ID)
        if not pid:
            return
        if self._suppress_click_pid == pid:
            # Click was on the checkbox itself — don't hijack active tab
            self._suppress_click_pid = None
            return
        self.page_clicked.emit(pid)

    def _on_item_changed(self, item: QTreeWidgetItem, _col: int) -> None:
        if self._building:
            return
        pid = item.data(0, _ROLE_PAGE_ID)
        if not pid:
            return
        checked = item.checkState(0) == Qt.CheckState.Checked
        page = self._pages_by_id.get(pid)
        if page is not None:
            if page.selected == checked:
                return
            page.selected = checked
        self._suppress_click_pid = pid
        QTimer.singleShot(0, self._clear_suppressed_click)
        self._update_count_label()
        self.selection_changed.emit()


class InspectorPanel(QFrame):
    """Right studio inspector for Solid Hatch settings, Metric Scale 1:1, and Export controls."""

    hatch_changed = Signal()
    thin_lines_toggled = Signal(bool)
    scale_changed = Signal()
    pick_2_points_clicked = Signal()
    auto_scale_grid_clicked = Signal()
    apply_scale_all_clicked = Signal()
    apply_hatch_all_clicked = Signal()
    export_clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("rightInspector")
        self.setFixedWidth(332)

        self._lang = "en"
        self._page: Optional[PageConfig] = None
        self._syncing = False
        self._settings = QSettings("CADFlowAEC", "CADFlow")
        saved_dir = self._settings.value("export/output_dir", "", type=str)
        self._output_dir: Optional[str] = saved_dir if (saved_dir and Path(saved_dir).is_dir()) else None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll = self.scroll
        scroll_body = QWidget()
        scroll_body.setObjectName("scrollBody")
        scroll_body.setMinimumWidth(0)
        body_layout = QVBoxLayout(scroll_body)
        body_layout.setContentsMargins(10, 10, 10, 10)
        body_layout.setSpacing(10)

        # ---- CARD 1: SOLID HATCH ----
        card1 = QFrame()
        card1.setObjectName("inspectorCard")
        c1 = QVBoxLayout(card1)
        c1.setContentsMargins(12, 10, 12, 12)
        c1.setSpacing(8)

        c1_hdr = QHBoxLayout()
        b1 = QLabel("1")
        b1.setObjectName("stepBadge")
        b1.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_sec_hatch = QLabel()
        self.lbl_sec_hatch.setObjectName("sectionTitle")
        self.chk_enable_hatch = QCheckBox()
        self.chk_enable_hatch.setChecked(True)
        self.chk_enable_hatch.toggled.connect(self._on_hatch_ui_changed)
        c1_hdr.addWidget(b1)
        c1_hdr.addWidget(self.lbl_sec_hatch)
        c1_hdr.addStretch()
        c1_hdr.addWidget(self.chk_enable_hatch)
        c1.addLayout(c1_hdr)

        # Small detail guard slider
        guard_row = QHBoxLayout()
        self.lbl_guard = QLabel()
        self.lbl_guard.setObjectName("mutedLabel")
        self.lbl_guard_val = QLabel("2.5 mm²")
        self.lbl_guard_val.setStyleSheet("font-family: Consolas, monospace; font-weight: 600;")
        guard_row.addWidget(self.lbl_guard)
        guard_row.addStretch()
        guard_row.addWidget(self.lbl_guard_val)
        c1.addLayout(guard_row)

        self.slider_min_area = QSlider(Qt.Orientation.Horizontal)
        self.slider_min_area.setRange(0, 20)  # 0.0 to 10.0 mm² in 0.5 steps
        self.slider_min_area.setValue(5)
        self.slider_min_area.valueChanged.connect(self._on_hatch_ui_changed)
        c1.addWidget(self.slider_min_area)

        self.lbl_guard_hint = QLabel()
        self.lbl_guard_hint.setWordWrap(True)
        c1.addWidget(self.lbl_guard_hint)

        self.chk_keep_outlines = QCheckBox()
        self.chk_keep_outlines.setChecked(True)
        self.chk_keep_outlines.toggled.connect(self._on_hatch_ui_changed)
        c1.addWidget(self.chk_keep_outlines)

        self.chk_remove_shading = QCheckBox()
        self.chk_remove_shading.setChecked(True)
        self.chk_remove_shading.toggled.connect(self._on_hatch_ui_changed)
        c1.addWidget(self.chk_remove_shading)

        self.chk_remove_semi = QCheckBox()
        self.chk_remove_semi.setChecked(True)
        self.chk_remove_semi.toggled.connect(self._on_hatch_ui_changed)
        c1.addWidget(self.chk_remove_semi)

        self.chk_remove_raster = QCheckBox()
        self.chk_remove_raster.setChecked(False)
        self.chk_remove_raster.toggled.connect(self._on_hatch_ui_changed)
        c1.addWidget(self.chk_remove_raster)

        self.chk_thin_lines = QCheckBox()
        self.chk_thin_lines.setChecked(False)
        self.chk_thin_lines.toggled.connect(self.thin_lines_toggled.emit)
        c1.addWidget(self.chk_thin_lines)

        # Detected color palette
        col_hdr = QHBoxLayout()
        self.lbl_colors = QLabel()
        self.lbl_colors.setObjectName("mutedLabel")
        self.btn_reset_colors = QPushButton()
        self.btn_reset_colors.setObjectName("ghostBtn")
        self.btn_reset_colors.clicked.connect(self._on_reset_colors)
        col_hdr.addWidget(self.lbl_colors)
        col_hdr.addStretch()
        col_hdr.addWidget(self.btn_reset_colors)
        c1.addLayout(col_hdr)

        self.color_list_container = QVBoxLayout()
        self.color_list_container.setSpacing(4)
        c1.addLayout(self.color_list_container)

        self.btn_apply_hatch_all = QPushButton()
        self.btn_apply_hatch_all.clicked.connect(self.apply_hatch_all_clicked.emit)
        c1.addWidget(self.btn_apply_hatch_all)

        body_layout.addWidget(card1)

        # ---- CARD 2: SCALE 1:1 (METRIC) ----
        card2 = QFrame()
        card2.setObjectName("inspectorCard")
        c2 = QVBoxLayout(card2)
        c2.setContentsMargins(12, 10, 12, 12)
        c2.setSpacing(8)

        c2_hdr = QHBoxLayout()
        b2 = QLabel("2")
        b2.setObjectName("stepBadge")
        b2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_sec_scale = QLabel()
        self.lbl_sec_scale.setObjectName("sectionTitle")
        c2_hdr.addWidget(b2)
        c2_hdr.addWidget(self.lbl_sec_scale)
        c2_hdr.addStretch()

        unit_box = QFrame()
        unit_box.setObjectName("segmentedContainer")
        ul = QHBoxLayout(unit_box)
        ul.setContentsMargins(2, 2, 2, 2)
        ul.setSpacing(2)
        self.btn_unit_mm = QPushButton("mm")
        self.btn_unit_mm.setObjectName("segBtn")
        self.btn_unit_mm.setProperty("active", True)
        self.btn_unit_mm.clicked.connect(lambda: self._set_unit("mm"))
        self.btn_unit_m = QPushButton("m")
        self.btn_unit_m.setObjectName("segBtn")
        self.btn_unit_m.setProperty("active", False)
        self.btn_unit_m.clicked.connect(lambda: self._set_unit("m"))
        ul.addWidget(self.btn_unit_mm)
        ul.addWidget(self.btn_unit_m)
        c2_hdr.addWidget(unit_box)
        c2.addLayout(c2_hdr)

        scale_row = QHBoxLayout()
        scale_col1 = QVBoxLayout()
        self.lbl_preset = QLabel()
        self.lbl_preset.setObjectName("mutedLabel")
        self.combo_scale = QComboBox()
        self.combo_scale.setFixedHeight(32)
        for s in STANDARD_SCALES:
            self.combo_scale.addItem(f"1 : {int(s)}", s)
        self.combo_scale.addItem("Custom", None)
        self.combo_scale.setCurrentText("1 : 100")
        self.combo_scale.currentIndexChanged.connect(self._on_preset_changed)
        scale_col1.addWidget(self.lbl_preset)
        scale_col1.addWidget(self.combo_scale)

        scale_col2 = QVBoxLayout()
        self.lbl_ratio = QLabel()
        self.lbl_ratio.setObjectName("mutedLabel")
        stepper_box = QFrame()
        stepper_box.setObjectName("stepperBox")
        stepper_box.setFixedHeight(32)
        st_l = QHBoxLayout(stepper_box)
        st_l.setContentsMargins(0, 0, 0, 0)
        st_l.setSpacing(0)

        self.btn_scale_minus = QPushButton("−")
        self.btn_scale_minus.setObjectName("stepLeftBtn")
        self.btn_scale_minus.setFixedSize(28, 30)
        self.btn_scale_minus.clicked.connect(lambda: self._nudge_scale(-1))

        self.spin_scale = QDoubleSpinBox()
        self.spin_scale.setObjectName("stepperSpin")
        self.spin_scale.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.spin_scale.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.spin_scale.setRange(0.01, 100000.0)
        self.spin_scale.setDecimals(2)
        self.spin_scale.setValue(100.0)
        self.spin_scale.valueChanged.connect(self._on_spin_scale_changed)

        self.btn_scale_plus = QPushButton("+")
        self.btn_scale_plus.setObjectName("stepRightBtn")
        self.btn_scale_plus.setFixedSize(28, 30)
        self.btn_scale_plus.clicked.connect(lambda: self._nudge_scale(1))

        st_l.addWidget(self.btn_scale_minus)
        st_l.addWidget(self.spin_scale, 1)
        st_l.addWidget(self.btn_scale_plus)

        scale_col2.addWidget(self.lbl_ratio)
        scale_col2.addWidget(stepper_box)

        scale_row.addLayout(scale_col1)
        scale_row.addLayout(scale_col2)
        c2.addLayout(scale_row)

        pick_row = QHBoxLayout()
        self.btn_pick2 = QPushButton()
        self.btn_pick2.setObjectName("pickBtn")
        self.btn_pick2.setProperty("active", False)
        self.btn_pick2.clicked.connect(self.pick_2_points_clicked.emit)
        self.btn_apply_scale_all = QPushButton()
        self.btn_apply_scale_all.clicked.connect(self.apply_scale_all_clicked.emit)
        pick_row.addWidget(self.btn_pick2, 1)
        pick_row.addWidget(self.btn_apply_scale_all)
        c2.addLayout(pick_row)

        self.btn_auto_grid = QPushButton()
        self.btn_auto_grid.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_auto_grid.clicked.connect(self.auto_scale_grid_clicked.emit)
        c2.addWidget(self.btn_auto_grid)

        body_layout.addWidget(card2)

        # ---- CARD 3: EXPORT OUTPUT ----
        card3 = QFrame()
        card3.setObjectName("inspectorCard")
        c3 = QVBoxLayout(card3)
        c3.setContentsMargins(12, 10, 12, 12)
        c3.setSpacing(8)

        c3_hdr = QHBoxLayout()
        b3 = QLabel("3")
        b3.setObjectName("stepBadge")
        b3.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_sec_export = QLabel()
        self.lbl_sec_export.setObjectName("sectionTitle")
        c3_hdr.addWidget(b3)
        c3_hdr.addWidget(self.lbl_sec_export)
        c3_hdr.addStretch()
        c3.addLayout(c3_hdr)

        self.chk_export_pdf = QCheckBox()
        self.chk_export_pdf.setChecked(True)
        c3.addWidget(self.chk_export_pdf)

        self.chk_export_dxf = QCheckBox()
        self.chk_export_dxf.setChecked(True)
        c3.addWidget(self.chk_export_dxf)

        dxf_grid = QHBoxLayout()
        lc = QVBoxLayout()
        self.lbl_dxf_layers = QLabel()
        self.lbl_dxf_layers.setObjectName("mutedLabel")
        self.combo_layers = QComboBox()
        self.combo_layers.setMinimumWidth(0)
        self.combo_layers.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.combo_layers.addItem("Auto (PDF OCG)", "ocg")
        self.combo_layers.addItem("Group by Color", "color")
        self.combo_layers.addItem("Single Layer", "single")
        lc.addWidget(self.lbl_dxf_layers)
        lc.addWidget(self.combo_layers)

        mc = QVBoxLayout()
        self.lbl_multi_dxf = QLabel()
        self.lbl_multi_dxf.setObjectName("mutedLabel")
        self.combo_multi = QComboBox()
        self.combo_multi.setMinimumWidth(0)
        self.combo_multi.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.combo_multi.addItem("1 DXF / page", "split")
        self.combo_multi.addItem("Combined 1 DXF", "combined")
        mc.addWidget(self.lbl_multi_dxf)
        mc.addWidget(self.combo_multi)

        dxf_grid.addLayout(lc, 1)
        dxf_grid.addLayout(mc, 1)
        c3.addLayout(dxf_grid)

        # Prominent Export Location Picker
        self.lbl_out_title = QLabel()
        self.lbl_out_title.setObjectName("mutedLabel")
        c3.addWidget(self.lbl_out_title)

        out_row = QHBoxLayout()
        out_row.setSpacing(6)
        self.edit_out_dir = QLineEdit()
        self.edit_out_dir.setMinimumWidth(0)
        self.edit_out_dir.setReadOnly(True)
        self.btn_browse_out = QPushButton()
        self.btn_browse_out.clicked.connect(self._choose_output_dir)
        out_row.addWidget(self.edit_out_dir, 1)
        out_row.addWidget(self.btn_browse_out)
        c3.addLayout(out_row)

        self.chk_ask_export_dir = QCheckBox()
        self.chk_ask_export_dir.setChecked(
            self._settings.value("export/ask_on_export", True, type=bool)
        )
        self.chk_ask_export_dir.toggled.connect(
            lambda v: self._settings.setValue("export/ask_on_export", bool(v))
        )
        c3.addWidget(self.chk_ask_export_dir)

        body_layout.addWidget(card3)
        body_layout.addStretch()

        scroll.setWidget(scroll_body)
        outer.addWidget(scroll, 1)

        # Sticky bottom Export CTA
        footer = QFrame()
        footer.setObjectName("inspectorFooter")
        fl = QVBoxLayout(footer)
        fl.setContentsMargins(10, 8, 10, 10)
        fl.setSpacing(6)
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.lbl_progress = QLabel("")
        self.lbl_progress.setObjectName("mutedLabel")
        self.lbl_progress.setVisible(False)
        self.btn_export = QPushButton()
        self.btn_export.setObjectName("primaryBtn")
        self.btn_export.clicked.connect(self.export_clicked.emit)
        fl.addWidget(self.lbl_progress)
        fl.addWidget(self.progress_bar)
        fl.addWidget(self.btn_export)
        outer.addWidget(footer)

        self.retranslate("en")

    def retranslate(self, lang: str) -> None:
        self._lang = lang
        self.lbl_sec_hatch.setText(tr(lang, "sec_hatch"))
        self.lbl_guard.setText(tr(lang, "small_detail_guard"))
        self.chk_keep_outlines.setText(tr(lang, "keep_outlines"))
        self.chk_remove_shading.setText(tr(lang, "remove_shading"))
        self.chk_remove_semi.setText(tr(lang, "remove_semi"))
        self.chk_remove_raster.setText(tr(lang, "remove_raster"))
        self.chk_thin_lines.setText(tr(lang, "thin_lines"))
        self.chk_thin_lines.setToolTip(tr(lang, "thin_lines_tip"))
        self.lbl_colors.setText(tr(lang, "detected_colors"))
        self.btn_reset_colors.setText(tr(lang, "reset"))
        self.btn_apply_hatch_all.setText(tr(lang, "apply_hatch_all"))
        self.lbl_sec_scale.setText(tr(lang, "sec_scale"))
        self.lbl_preset.setText(tr(lang, "preset_scale"))
        self.lbl_ratio.setText(tr(lang, "factor_ratio"))
        self.set_pick_active(bool(self.btn_pick2.property("active")))
        self.btn_auto_grid.setText(tr(lang, "auto_scale_grid"))
        self.btn_auto_grid.setToolTip(tr(lang, "auto_scale_grid_tip"))
        self.btn_apply_scale_all.setText(tr(lang, "apply_all_pages"))
        self.lbl_sec_export.setText(tr(lang, "sec_export"))
        self.chk_export_pdf.setText(tr(lang, "export_clean_pdf"))
        self.chk_export_dxf.setText(tr(lang, "export_dxf"))
        self.lbl_dxf_layers.setText(tr(lang, "dxf_layers"))
        self.lbl_multi_dxf.setText(tr(lang, "multi_page_dxf"))
        self.combo_layers.setItemText(0, tr(lang, "layer_ocg"))
        self.combo_layers.setItemText(1, tr(lang, "layer_color"))
        self.combo_layers.setItemText(2, tr(lang, "layer_single"))
        self.combo_multi.setItemText(0, tr(lang, "multi_split"))
        self.combo_multi.setItemText(1, tr(lang, "multi_combined"))
        self.lbl_out_title.setText(tr(lang, "output_folder"))
        self.btn_browse_out.setText(tr(lang, "choose_folder"))
        self.chk_ask_export_dir.setText(tr(lang, "ask_export_dir"))
        self._update_out_dir_label()
        self._update_guard_hint()
        if self._page is not None:
            self._rebuild_color_checklist(self._page)

    def should_ask_export_dir(self) -> bool:
        return self.chk_ask_export_dir.isChecked()

    def get_output_dir(self) -> Optional[str]:
        return self._output_dir

    def set_output_dir(self, folder: Optional[str]) -> None:
        self._output_dir = folder if folder else None
        self._settings.setValue("export/output_dir", self._output_dir or "")
        self._update_out_dir_label()

    def set_export_count(self, selected_pages_count: int) -> None:
        if selected_pages_count > 0:
            self.btn_export.setEnabled(True)
            self.btn_export.setText(tr(self._lang, "export_now", count=selected_pages_count))
        else:
            self.btn_export.setEnabled(False)
            self.btn_export.setText(tr(self._lang, "export_none"))

    def set_pick_active(self, active: bool) -> None:
        self.btn_pick2.setProperty("active", active)
        self.btn_pick2.setText(
            tr(self._lang, "cancel_pick" if active else "pick_2_pts")
        )
        self.btn_pick2.style().unpolish(self.btn_pick2)
        self.btn_pick2.style().polish(self.btn_pick2)

    def bind_page(self, page: Optional[PageConfig]) -> None:
        self._page = page
        self._syncing = True
        if page is None:
            self._clear_color_checklist()
            self._syncing = False
            return

        h = page.hatch
        self.chk_enable_hatch.setChecked(h.enabled)
        self.slider_min_area.setValue(int(round(h.min_area_mm2 * 2)))
        self.lbl_guard_val.setText(f"{h.min_area_mm2:.1f} mm²")
        self.chk_keep_outlines.setChecked(h.keep_outlines)
        self.chk_remove_shading.setChecked(h.remove_shading)
        self.chk_remove_semi.setChecked(h.remove_semi_transparent)
        self.chk_remove_raster.setChecked(h.remove_raster_images)
        self._update_guard_hint()
        self._rebuild_color_checklist(page)

        s = page.scale
        self.spin_scale.setValue(s.scale_denominator)
        if s.exact_pt_to_mm is not None:
            self.spin_scale.setToolTip(f"Exact calibrated ratio: 1 : {s.scale_denominator:.8f}")
        else:
            self.spin_scale.setToolTip("")
        idx = self.combo_scale.findData(s.scale_denominator)
        self.combo_scale.setCurrentIndex(
            idx if (idx >= 0 and s.exact_pt_to_mm is None) else self.combo_scale.count() - 1
        )
        self._sync_unit_buttons(s.unit)

        self._syncing = False

    def get_export_options(self) -> ExportOptions:
        return ExportOptions(
            export_clean_pdf=self.chk_export_pdf.isChecked(),
            export_dxf=self.chk_export_dxf.isChecked(),
            dxf_layer_mode=str(self.combo_layers.currentData()),
            dxf_multi_page_mode=str(self.combo_multi.currentData()),
            output_dir=self._output_dir,
        )

    def _clear_color_checklist(self) -> None:
        while self.color_list_container.count():
            item = self.color_list_container.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _rebuild_color_checklist(self, page: PageConfig) -> None:
        self._clear_color_checklist()
        if not page.color_groups:
            lbl = QLabel("—")
            lbl.setObjectName("mutedLabel")
            self.color_list_container.addWidget(lbl)
            return

        for grp in page.color_groups[:14]:
            row = QWidget()
            row.setObjectName("colorRowWidget")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(4, 2, 4, 2)
            rl.setSpacing(6)

            chk = QCheckBox()
            chk.setChecked(grp.color_hex not in page.hatch.kept_color_hexes)
            chk.toggled.connect(
                lambda checked, hx=grp.color_hex: self._on_color_toggled(hx, checked)
            )

            swatch = QLabel()
            swatch.setFixedSize(14, 14)
            swatch.setStyleSheet(
                f"background-color: {grp.color_hex}; border: 1px solid #64748b; border-radius: 3px;"
            )

            tag = (
                tr(self._lang, "white_tag")
                if grp.is_white
                else (
                    f"{grp.color_hex.upper()} · {tr(self._lang, 'semi_tag')}"
                    if grp.has_semi_transparent
                    else f"{grp.color_hex.upper()} ({grp.area_pct:.1f}%)"
                )
            )
            lbl_name = QLabel(tag)
            lbl_cnt = QLabel(str(grp.count))
            lbl_cnt.setObjectName("mutedLabel")
            lbl_cnt.setStyleSheet("font-family: Consolas, monospace;")

            rl.addWidget(chk)
            rl.addWidget(swatch)
            rl.addWidget(lbl_name, 1)
            rl.addWidget(lbl_cnt)
            self.color_list_container.addWidget(row)

    def _on_color_toggled(self, color_hex: str, checked: bool) -> None:
        if self._syncing or self._page is None:
            return
        if checked:
            self._page.hatch.kept_color_hexes.discard(color_hex)
        else:
            self._page.hatch.kept_color_hexes.add(color_hex)
        self.hatch_changed.emit()

    def _on_reset_colors(self) -> None:
        if self._page is None:
            return
        self._page.hatch.min_area_mm2 = 2.5
        self._page.hatch.kept_color_hexes = {
            g.color_hex for g in self._page.color_groups if g.is_white
        }
        self.bind_page(self._page)
        self.hatch_changed.emit()

    def _update_guard_hint(self) -> None:
        val = self.slider_min_area.value() * 0.5
        self.lbl_guard_val.setText(f"{val:.1f} mm²")
        if val <= 0.5:
            self.lbl_guard_hint.setText(tr(self._lang, "guard_warn"))
            self.lbl_guard_hint.setStyleSheet("color: #f43f5e; font-size: 11px;")
        else:
            self.lbl_guard_hint.setText(tr(self._lang, "guard_protected"))
            self.lbl_guard_hint.setStyleSheet("color: #22c55e; font-size: 11px;")

    def _on_hatch_ui_changed(self) -> None:
        self._update_guard_hint()
        if self._syncing or self._page is None:
            return
        h = self._page.hatch
        h.enabled = self.chk_enable_hatch.isChecked()
        h.min_area_mm2 = self.slider_min_area.value() * 0.5
        h.keep_outlines = self.chk_keep_outlines.isChecked()
        h.remove_shading = self.chk_remove_shading.isChecked()
        h.remove_semi_transparent = self.chk_remove_semi.isChecked()
        h.remove_raster_images = self.chk_remove_raster.isChecked()
        self.hatch_changed.emit()

    def _sync_unit_buttons(self, unit: str) -> None:
        self.btn_unit_mm.setProperty("active", unit == "mm")
        self.btn_unit_m.setProperty("active", unit == "m")
        for b in (self.btn_unit_mm, self.btn_unit_m):
            b.style().unpolish(b)
            b.style().polish(b)

    def _set_unit(self, unit: str) -> None:
        self._sync_unit_buttons(unit)
        if self._page is not None:
            self._page.scale.unit = unit
            self.scale_changed.emit()

    def _on_preset_changed(self) -> None:
        if self._syncing or self._page is None:
            return
        val = self.combo_scale.currentData()
        if val is not None:
            self._syncing = True
            self.spin_scale.setValue(float(val))
            self.spin_scale.setToolTip("")
            self._syncing = False
            self._page.scale.scale_denominator = float(val)
            self._page.scale.exact_pt_to_mm = None
            self._page.scale.calibrated_by_2pt = False
            self.scale_changed.emit()

    def _on_spin_scale_changed(self, value: float) -> None:
        if self._syncing or self._page is None:
            return
        self._page.scale.scale_denominator = float(value)
        self._page.scale.exact_pt_to_mm = None
        self.spin_scale.setToolTip("")
        idx = self.combo_scale.findData(float(value))
        self._syncing = True
        self.combo_scale.setCurrentIndex(idx if idx >= 0 else self.combo_scale.count() - 1)
        self._syncing = False
        self.scale_changed.emit()

    def _nudge_scale(self, direction: int) -> None:
        cur = self.spin_scale.value()
        step = 50.0 if cur >= 200.0 else (10.0 if cur >= 50.0 else 5.0)
        new_val = max(1.0, round(cur + direction * step, 2))
        self.spin_scale.setValue(new_val)

    def _choose_output_dir(self) -> None:
        start = self._output_dir or (
            str(Path(self._page.pdf_path).parent) if self._page else ""
        )
        chosen = QFileDialog.getExistingDirectory(
            self, tr(self._lang, "choose_export_title"), start
        )
        if chosen:
            self.set_output_dir(chosen)

    def _update_out_dir_label(self) -> None:
        self.edit_out_dir.setPlaceholderText(tr(self._lang, "same_as_input"))
        if self._output_dir:
            self.edit_out_dir.setText(self._output_dir)
            self.edit_out_dir.setToolTip(self._output_dir)
        else:
            self.edit_out_dir.setText("")
            self.edit_out_dir.setToolTip(tr(self._lang, "same_as_input"))
