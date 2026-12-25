"""Main Antigravity-styled Multi-Tab Studio Window for CADFlow."""

from __future__ import annotations

from pathlib import Path
import sys
import threading
from typing import Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import QSettings, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QIcon,
    QKeySequence,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from app import __author__, __version__
from app.core.batch_runner import run_export_batch
from app.core.pdf_analyzer import analyze_pdf
from app.core.progress import EtaEstimator, TaskCancelledError, format_duration
from app.core.updater import (
    AppUpdateController,
    ReleaseInfo,
    can_overwrite_exe,
    cleanup_old_update_artifacts,
    current_exe_path,
    current_version_label,
    launch_windows_self_update,
)
from app.i18n import tr
from app.models import ExportOptions, ExportPageReport, PageConfig
from app.ui.panels import (
    CloseIconButton,
    FilesPagesPanel,
    GridAutoScaleDialog,
    InspectorPanel,
    PickScaleDialog,
)
from app.ui.pdf_canvas import CameraState, PdfPreviewCanvas
from app.ui.progress_widgets import FloatingProgressPill, StatusBarProgressWidget
from app.ui.theme import asset_path, build_palette, build_stylesheet
from app.ui.update_dialog import UpdateDialog, make_update_icon


class _ExportWorker(QThread):
    detailed_progress = Signal(float, str)
    finished_reports = Signal(list)
    cancelled = Signal()

    def __init__(
        self, pages: List[PageConfig], options: ExportOptions, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._pages = pages
        self._options = options
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            reports = run_export_batch(
                self._pages,
                self._options,
                detailed_progress_cb=lambda frac, detail: self.detailed_progress.emit(frac, detail),
                cancel_check=self._cancel_event.is_set,
            )
            if self._cancel_event.is_set():
                self.cancelled.emit()
            else:
                self.finished_reports.emit(reports)
        except TaskCancelledError:
            self.cancelled.emit()


class _LoadPdfWorker(QThread):
    progress = Signal(float, str)
    loaded = Signal(list, list)  # (List[PageConfig], List[Tuple[str, str]])
    cancelled = Signal()

    def __init__(self, pdf_paths: List[str], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._pdf_paths = list(pdf_paths)
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        all_pages: List[PageConfig] = []
        errors: List[Tuple[str, str]] = []
        n = max(len(self._pdf_paths), 1)
        try:
            for idx, path in enumerate(self._pdf_paths):
                if self._cancel_event.is_set():
                    self.cancelled.emit()
                    return
                base = idx / float(n)
                span = 1.0 / float(n)
                try:
                    analyzed = analyze_pdf(
                        path,
                        progress_cb=lambda f, detail, b=base, s=span: self.progress.emit(
                            b + s * f, detail
                        ),
                        cancel_check=self._cancel_event.is_set,
                    )
                    all_pages.extend(analyzed)
                except TaskCancelledError:
                    self.cancelled.emit()
                    return
                except Exception as exc:
                    errors.append((path, str(exc)))
            self.progress.emit(1.0, "Ready")
            self.loaded.emit(all_pages, errors)
        except TaskCancelledError:
            self.cancelled.emit()


class MainWindow(QMainWindow):
    """CADFlow 3-Panel Studio Window with Multi-Tab Project Workspace."""

    def __init__(self, initial_pdfs: Optional[List[str]] = None) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self.setMinimumSize(1024, 620)
        self.resize(1380, 840)

        self._lang: str = "en"
        self._dark_theme: bool = False  # Default to Light Mode

        logo_file = asset_path("logo.png")
        if Path(logo_file).is_file():
            self.setWindowIcon(QIcon(logo_file))

        self._pages: List[PageConfig] = []
        self._pages_by_id: Dict[str, PageConfig] = {}
        self._open_tabs: List[str] = []  # ordered list of page_ids
        self._active_page_id: Optional[str] = None
        self._tab_cameras: Dict[str, CameraState] = {}
        self._syncing_tabs: bool = False
        self._export_worker: Optional[_ExportWorker] = None
        self._load_worker: Optional[_LoadPdfWorker] = None

        # Unified Option 2 Progress & Real-Time ETA controller state
        self._eta = EtaEstimator()
        self._active_task_source: Optional[str] = None  # "export" | "load" | "preview"
        self._active_task_title: str = ""
        self._active_task_short: str = ""
        self._active_task_detail: str = ""
        self._active_task_frac: float = 0.0
        self._active_task_cancellable: bool = False

        self._eta_timer = QTimer(self)
        self._eta_timer.setInterval(250)
        self._eta_timer.timeout.connect(self._refresh_running_progress_ui)

        self._hide_progress_timer = QTimer(self)
        self._hide_progress_timer.setSingleShot(True)
        self._hide_progress_timer.timeout.connect(self._hide_task_progress)

        self._build_ui()

        # In-app online Auto-Updater (checks GitHub Release latest/version.json silently)
        cleanup_old_update_artifacts()
        self._manual_update_check = False
        self.updater = AppUpdateController(parent=self)
        self.updater.update_available.connect(self._on_update_available)
        self.updater.up_to_date.connect(self._on_up_to_date)
        self.updater.check_failed.connect(self._on_update_check_failed)

        self._apply_theme()
        self._retranslate()

        if self._ui_settings.value("updates/auto_check", True, type=bool):
            QTimer.singleShot(2500, lambda: self.updater.check_async(manual=False))

        # Global Escape shortcut cancels Pick 2 Points immediately regardless of focus
        self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc_shortcut.activated.connect(self._on_escape_pressed)

        # Standard CAD/PDF Thin Lines toggle shortcut (Ctrl+5)
        self._thin_lines_shortcut = QShortcut(QKeySequence("Ctrl+5"), self)
        self._thin_lines_shortcut.activated.connect(self._toggle_thin_lines_shortcut)

        if initial_pdfs:
            self.load_pdf_paths(initial_pdfs, async_mode=False)

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("studioRoot")
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(8, 8, 8, 8)
        root_layout.setSpacing(8)

        # ---- TOP STUDIO HEADER BAR ----
        header = QFrame()
        header.setObjectName("topHeader")
        header.setFixedHeight(50)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 6, 12, 6)
        hl.setSpacing(8)

        # Brand button with AI-generated logo (clicks open About dialog with Author credit)
        self.btn_brand = QPushButton(f"  CADFlow  v{__version__[:3]}")
        self.btn_brand.setObjectName("brandBtn")
        self.btn_brand.setStyleSheet("font-size: 13px; font-weight: 700;")
        logo_file = asset_path("logo.png")
        if Path(logo_file).is_file():
            self.btn_brand.setIcon(QIcon(logo_file))
            self.btn_brand.setIconSize(QSize(26, 26))
        self.btn_brand.setToolTip(f"CADFlow v{__version__} — Author: {__author__}")
        self.btn_brand.clicked.connect(self._show_about_dialog)

        self.btn_open_pdf = QPushButton()
        self.btn_open_pdf.clicked.connect(self._on_open_pdfs)
        self.btn_add_folder = QPushButton()
        self.btn_add_folder.setObjectName("ghostBtn")
        self.btn_add_folder.clicked.connect(self._on_add_folder)

        hl.addWidget(self.btn_brand)
        hl.addSpacing(6)
        hl.addWidget(self.btn_open_pdf)
        hl.addWidget(self.btn_add_folder)
        hl.addStretch(1)

        # Center segmented View Mode switcher
        seg_box = QFrame()
        seg_box.setObjectName("segmentedContainer")
        sl = QHBoxLayout(seg_box)
        sl.setContentsMargins(3, 3, 3, 3)
        sl.setSpacing(2)
        self.view_buttons: Dict[str, QPushButton] = {}
        for mode in ("original", "highlight", "cleaned"):
            btn = QPushButton()
            btn.setObjectName("segBtn")
            btn.setProperty("active", mode == "highlight")
            btn.clicked.connect(lambda _=False, m=mode: self._set_view_mode(m))
            sl.addWidget(btn)
            self.view_buttons[mode] = btn
        hl.addWidget(seg_box)
        hl.addStretch(1)

        # Non-intrusive tonal Update Available pill (hidden until newer build detected)
        self.btn_update = QPushButton("Update")
        self.btn_update.setObjectName("updatePillBtn")
        self.btn_update.setFixedHeight(28)
        self.btn_update.setIconSize(QSize(15, 15))
        self.btn_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_update.setVisible(False)
        self.btn_update.clicked.connect(self._open_update_dialog)
        hl.addWidget(self.btn_update)

        # Segmented Light / Dark Grey switcher
        theme_box = QFrame()
        theme_box.setObjectName("segmentedContainer")
        thl = QHBoxLayout(theme_box)
        thl.setContentsMargins(2, 2, 2, 2)
        thl.setSpacing(2)
        self.btn_light = QPushButton("Light")
        self.btn_light.setObjectName("segBtn")
        self.btn_light.setProperty("active", True)
        self.btn_light.clicked.connect(lambda: self._set_theme(False))
        self.btn_dark = QPushButton("Dark Grey")
        self.btn_dark.setObjectName("segBtn")
        self.btn_dark.setProperty("active", False)
        self.btn_dark.clicked.connect(lambda: self._set_theme(True))
        thl.addWidget(self.btn_light)
        thl.addWidget(self.btn_dark)

        self.btn_lang = QPushButton("EN")
        self.btn_lang.setStyleSheet("font-family: Consolas, monospace; font-weight: 700;")
        self.btn_lang.clicked.connect(self._toggle_lang)
        hl.addWidget(theme_box)
        hl.addWidget(self.btn_lang)

        root_layout.addWidget(header)

        # ---- MAIN 3-PANEL BODY (RESIZABLE LEFT SIDEBAR VIA QSPLITTER) ----
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)

        self._ui_settings = QSettings("CADFlowAEC", "CADFlow")
        saved_left_w = max(210, min(600, int(self._ui_settings.value("ui/left_sidebar_width", 272))))

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.setHandleWidth(8)

        # Left Sidebar (resizable by dragging splitter handle)
        self.left_panel = FilesPagesPanel()
        self.left_panel.page_clicked.connect(self.open_page_tab)
        self.left_panel.selection_changed.connect(self._on_selection_changed)
        self.left_panel.file_close_requested.connect(self._on_close_file_requested)
        self.left_panel.page_close_requested.connect(self._on_close_page_requested)
        self.left_panel.close_all_requested.connect(self._on_close_all_files)
        self.main_splitter.addWidget(self.left_panel)

        # Center Workspace: Unified 12px Rounded Card (Multi-Tab Bar + Banner + Canvas + HUD Bar)
        center = QFrame()
        center.setObjectName("centerWorkspace")
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(1, 1, 1, 1)
        center_layout.setSpacing(0)

        # Multi-tab bar strip
        tab_strip = QFrame()
        tab_strip.setObjectName("tabStripBar")
        tab_strip.setFixedHeight(40)
        tl = QHBoxLayout(tab_strip)
        tl.setContentsMargins(6, 0, 8, 0)
        tl.setSpacing(4)

        self.tab_bar = QTabBar()
        self.tab_bar.setDrawBase(False)  # Eliminates broken double line under tabs & + button
        self.tab_bar.setTabsClosable(False)  # Custom spacious hover-glow close button per tab
        self.tab_bar.setMovable(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setElideMode(Qt.TextElideMode.ElideRight)
        self.tab_bar.currentChanged.connect(self._on_tab_current_changed)
        self.tab_bar.tabMoved.connect(self._on_tab_moved)
        tl.addWidget(self.tab_bar, 1)

        self.btn_add_tab = QPushButton("+")
        self.btn_add_tab.setObjectName("addTabBtn")
        self.btn_add_tab.setFixedSize(28, 28)
        self.btn_add_tab.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_tab.clicked.connect(self._show_add_tab_menu)
        tl.addWidget(self.btn_add_tab)

        center_layout.addWidget(tab_strip)

        # Top info banner (Pick 2 points / Scan warning / Hatch count)
        self.banner_frame = QFrame()
        self.banner_frame.setObjectName("canvasBanner")
        bl = QHBoxLayout(self.banner_frame)
        bl.setContentsMargins(12, 5, 12, 5)
        bl.setSpacing(8)
        self.lbl_banner = QLabel()
        self.lbl_banner.setMinimumWidth(60)
        self.lbl_banner.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.btn_banner_cancel = QPushButton()
        self.btn_banner_cancel.setVisible(False)
        self.btn_banner_cancel.clicked.connect(self._cancel_pick_mode)
        self.lbl_hatch_badge = QLabel()
        self.lbl_hatch_badge.setObjectName("mutedLabel")
        self.lbl_hatch_badge.setSizePolicy(
            QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred
        )
        bl.addWidget(self.lbl_banner, 1)
        bl.addWidget(self.btn_banner_cancel)
        bl.addWidget(self.lbl_hatch_badge)
        center_layout.addWidget(self.banner_frame)

        # Interactive Vector PDF Canvas + Option 2 Floating Emerald Progress Pill
        self.canvas = PdfPreviewCanvas()
        self.canvas.cursor_moved.connect(self._on_cursor_moved)
        self.canvas.zoom_changed.connect(self._on_zoom_changed)
        self.canvas.two_points_picked.connect(self._on_two_points_picked)
        self.canvas.pick_step_changed.connect(self._on_pick_step_changed)
        self.canvas.preview_task_started.connect(self._on_preview_task_started)
        self.canvas.preview_task_progress.connect(self._on_preview_task_progress)
        self.canvas.preview_task_finished.connect(self._on_preview_task_finished)
        self.canvas.preview_task_cancelled.connect(self._on_preview_task_cancelled)
        self.canvas.view_mode_reverted.connect(self._on_view_mode_reverted)
        self.canvas.grid_detection_ready.connect(self._on_grid_detection_ready)

        self.progress_pill = FloatingProgressPill(self.canvas)
        self.progress_pill.cancel_requested.connect(self._cancel_active_task)
        self.canvas.resized.connect(self.progress_pill.reposition)
        center_layout.addWidget(self.canvas, 1)

        # Bottom Canvas HUD Strip (Sheet Info / Unified 30px DPI + Zoom Stepper + Fit)
        hud_bar = QFrame()
        hud_bar.setObjectName("hudBar")
        hud_bar.setFixedHeight(42)
        hudl = QHBoxLayout(hud_bar)
        hudl.setContentsMargins(12, 0, 12, 0)
        hudl.setSpacing(8)

        self.lbl_sheet_info = QLabel("—")
        self.lbl_sheet_info.setStyleSheet("font-family: Consolas, monospace;")
        hudl.addWidget(self.lbl_sheet_info, 0, Qt.AlignmentFlag.AlignVCenter)
        hudl.addStretch()

        self.combo_dpi = QComboBox()
        self.combo_dpi.setObjectName("hudCombo")
        self.combo_dpi.setFixedHeight(30)
        self.combo_dpi.setFixedWidth(100)
        self.combo_dpi.setCursor(Qt.CursorShape.PointingHandCursor)
        for dpi in (150, 300, 450):
            self.combo_dpi.addItem(f"{dpi} DPI", dpi)
        self.combo_dpi.setCurrentIndex(1)  # Default 300 DPI
        self.combo_dpi.currentIndexChanged.connect(self._on_dpi_changed)
        hudl.addWidget(self.combo_dpi, 0, Qt.AlignmentFlag.AlignVCenter)

        # Crisp unified Zoom Stepper (- | 100% | +), exact 30px height matching DPI & Fit
        self.zoom_box = QFrame()
        self.zoom_box.setObjectName("stepperBox")
        self.zoom_box.setFixedHeight(30)
        zl = QHBoxLayout(self.zoom_box)
        zl.setContentsMargins(0, 0, 0, 0)
        zl.setSpacing(0)

        btn_zout = QPushButton("−")
        btn_zout.setObjectName("stepLeftBtn")
        btn_zout.setFixedSize(28, 28)
        btn_zout.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_zout.clicked.connect(lambda: self.canvas.zoom_by(1 / 1.25))

        self.lbl_zoom = QLabel("100%")
        self.lbl_zoom.setStyleSheet(
            "font-family: Consolas, monospace; font-weight: 600; min-width: 52px;"
        )
        self.lbl_zoom.setAlignment(Qt.AlignmentFlag.AlignCenter)

        btn_zin = QPushButton("+")
        btn_zin.setObjectName("stepRightBtn")
        btn_zin.setFixedSize(28, 28)
        btn_zin.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_zin.clicked.connect(lambda: self.canvas.zoom_by(1.25))

        zl.addWidget(btn_zout)
        zl.addWidget(self.lbl_zoom)
        zl.addWidget(btn_zin)
        hudl.addWidget(self.zoom_box, 0, Qt.AlignmentFlag.AlignVCenter)

        self.btn_fit = QPushButton()
        self.btn_fit.setObjectName("hudBtn")
        self.btn_fit.setFixedHeight(30)
        self.btn_fit.setMinimumWidth(48)
        self.btn_fit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fit.clicked.connect(self.canvas.fit_to_view)
        hudl.addWidget(self.btn_fit, 0, Qt.AlignmentFlag.AlignVCenter)
        center_layout.addWidget(hud_bar)

        self.main_splitter.addWidget(center)
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([saved_left_w, max(600, 1060 - saved_left_w)])
        self.main_splitter.splitterMoved.connect(self._on_splitter_moved)
        body.addWidget(self.main_splitter, 1)

        # Right Inspector Panel
        self.inspector = InspectorPanel()
        self.inspector.hatch_changed.connect(self._on_hatch_changed)
        self.inspector.thin_lines_toggled.connect(self._on_thin_lines_toggled)
        self.inspector.scale_changed.connect(self._on_scale_changed)
        self.inspector.pick_2_points_clicked.connect(self._toggle_pick_mode)
        self.inspector.auto_scale_grid_clicked.connect(self._on_auto_scale_grid)
        self.inspector.apply_scale_all_clicked.connect(self._apply_scale_to_all)
        self.inspector.apply_hatch_all_clicked.connect(self._apply_hatch_to_all)
        self.inspector.export_clicked.connect(self._start_export)
        body.addWidget(self.inspector)

        root_layout.addLayout(body, 1)

        # ---- BOTTOM STATUS BAR (AUTHOR CREDIT + SYNCED EMERALD PROGRESS BAR) ----
        status = QFrame()
        status.setObjectName("statusBarFrame")
        status.setFixedHeight(32)
        stl = QHBoxLayout(status)
        stl.setContentsMargins(12, 2, 12, 2)
        stl.setSpacing(8)
        self.lbl_status = QLabel()
        self.lbl_status.setObjectName("mutedLabel")
        self.lbl_author = QLabel(f"  |  Author: {__author__}")
        self.lbl_author.setStyleSheet("font-weight: 600; font-size: 11px;")

        # Synced compact emerald progress bar in the center-right status bar slot
        self.status_progress = StatusBarProgressWidget()

        self.lbl_coords = QLabel("X: 0.0 mm   Y: 0.0 mm")
        self.lbl_coords.setStyleSheet("font-family: Consolas, monospace;")
        self.lbl_scale_status = QLabel("1:100 (mm)")
        self.lbl_scale_status.setStyleSheet("font-family: Consolas, monospace; font-weight: 600;")
        stl.addWidget(self.lbl_status)
        stl.addWidget(self.lbl_author)
        stl.addStretch()
        stl.addWidget(self.status_progress)
        stl.addSpacing(8)
        stl.addWidget(self.lbl_coords)
        stl.addSpacing(14)
        stl.addWidget(self.lbl_scale_status)
        root_layout.addWidget(status)

        self.setCentralWidget(root)

    # ---- Theme, About, Auto-Updater & Localization ----
    def _apply_theme(self) -> None:
        app = QApplication.instance()
        if app is not None:
            app.setPalette(build_palette(self._dark_theme))
            app.setStyleSheet(build_stylesheet(self._dark_theme))
        self.canvas.set_dark_theme(self._dark_theme)
        self.btn_light.setProperty("active", not self._dark_theme)
        self.btn_dark.setProperty("active", self._dark_theme)
        for b in (self.btn_light, self.btn_dark):
            b.style().unpolish(b)
            b.style().polish(b)
        upd_bg = "#243b55" if self._dark_theme else "#dbeafe"
        upd_hover = "#2f4e71" if self._dark_theme else "#bfdbfe"
        upd_fg = "#93c5fd" if self._dark_theme else "#1d4ed8"
        upd_bd = "#3b6694" if self._dark_theme else "#93c5fd"
        self.btn_update.setStyleSheet(
            f"QPushButton#updatePillBtn {{ background-color: {upd_bg}; color: {upd_fg}; "
            f"border: 1px solid {upd_bd}; border-radius: 14px; padding: 0 11px 0 9px; "
            f"font-size: 12px; font-weight: 600; }}"
            f"QPushButton#updatePillBtn:hover {{ background-color: {upd_hover}; }}"
        )
        self.btn_update.setIcon(make_update_icon(upd_fg, size=15))

    def _set_theme(self, dark: bool) -> None:
        self._dark_theme = dark
        self._apply_theme()

    def _toggle_theme(self) -> None:
        self._dark_theme = not self._dark_theme
        self._apply_theme()

    def _check_for_updates_manual(self) -> None:
        self._manual_update_check = True
        self.updater.check_async(manual=True)

    def _on_update_available(self, info: object) -> None:
        if not isinstance(info, ReleaseInfo):
            return
        self.btn_update.setText(tr(self._lang, "update_pill", version=f"v{info.version}"))
        self.btn_update.setToolTip(tr(self._lang, "update_pill_tip"))
        self.btn_update.setVisible(True)
        if self._manual_update_check:
            self._manual_update_check = False
            self._open_update_dialog(info)

    def _on_up_to_date(self, cur_label: str) -> None:
        self._manual_update_check = False
        QMessageBox.information(
            self,
            tr(self._lang, "update_up_to_date_title"),
            tr(self._lang, "update_up_to_date_msg", version=cur_label),
        )

    def _on_update_check_failed(self, err: str) -> None:
        self._manual_update_check = False
        QMessageBox.warning(
            self,
            "CADFlow",
            tr(self._lang, "update_check_failed", error=err),
        )

    def _open_update_dialog(self, info: object = None) -> None:
        release = info if isinstance(info, ReleaseInfo) else self.updater.latest_release
        if release is None:
            self._check_for_updates_manual()
            return
        dlg = UpdateDialog(
            release=release,
            updater=self.updater,
            lang=self._lang,
            dark_mode=self._dark_theme,
            on_apply_callback=self._apply_staged_update,
            parent=self,
        )
        dlg.exec()

    def _apply_staged_update(self, staged_exe_path: str) -> None:
        """Verify write access, stop active workers/caches, launch Windows EXE swapper, and quit cleanly."""
        exe = current_exe_path()
        if exe is not None and sys.platform == "win32" and not can_overwrite_exe(exe):
            QMessageBox.warning(
                self,
                "Folder Permission Required",
                f"Cannot overwrite '{exe.name}' directly in:\n{exe.parent}\n\n"
                "Please move CADFlow.exe to Desktop or Documents (writable folder), "
                f"or replace it manually using the verified update file:\n{staged_exe_path}",
            )
            return

        self._eta_timer.stop()
        self._hide_progress_timer.stop()
        if self._export_worker is not None and self._export_worker.isRunning():
            self._export_worker.request_cancel()
            self._export_worker.wait(3000)
        if self._load_worker is not None and self._load_worker.isRunning():
            self._load_worker.request_cancel()
            self._load_worker.wait(3000)
        self.canvas.close_caches()
        if exe is not None and sys.platform == "win32":
            self.updater.shutdown()
            launch_windows_self_update(exe, Path(staged_exe_path))
            QTimer.singleShot(50, self._quit_for_update)

    def _quit_for_update(self) -> None:
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _show_about_dialog(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("About CADFlow")
        dlg.setFixedWidth(350)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 20, 20, 18)
        lay.setSpacing(10)

        logo_lbl = QLabel()
        logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_file = asset_path("logo.png")
        if Path(logo_file).is_file():
            pm = QPixmap(logo_file).scaled(
                76,
                76,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            logo_lbl.setPixmap(pm)
        lay.addWidget(logo_lbl)

        title = QLabel(f"CADFlow {current_version_label()}")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        lay.addWidget(title)

        sub = QLabel("Construction PDF Solid Hatch Cleaner & 1:1 CAD Exporter")
        sub.setObjectName("mutedLabel")
        sub.setWordWrap(True)
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(sub)

        author_lbl = QLabel(f"Author: {__author__}")
        author_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        author_lbl.setStyleSheet("font-size: 13px; font-weight: 700; padding: 4px;")
        lay.addWidget(author_lbl)

        chk_auto = QCheckBox(tr(self._lang, "update_auto_check"))
        chk_auto.setChecked(self._ui_settings.value("updates/auto_check", True, type=bool))
        chk_auto.toggled.connect(
            lambda checked: self._ui_settings.setValue("updates/auto_check", bool(checked))
        )
        lay.addWidget(chk_auto)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_check = QPushButton(tr(self._lang, "update_check_btn"))
        btn_check.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_check.clicked.connect(lambda: (dlg.accept(), self._check_for_updates_manual()))
        btn_row.addWidget(btn_check)

        btn_ok = QPushButton("OK")
        btn_ok.setObjectName("primaryBtn")
        btn_ok.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_ok.clicked.connect(dlg.accept)
        btn_row.addWidget(btn_ok)
        lay.addLayout(btn_row)
        dlg.exec()

    def _on_dpi_changed(self) -> None:
        dpi = self.combo_dpi.currentData()
        if dpi is not None:
            self.canvas.set_preview_dpi(int(dpi))

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self.updater.shutdown()
        self._eta_timer.stop()
        self._hide_progress_timer.stop()
        if self._export_worker is not None and self._export_worker.isRunning():
            self._export_worker.request_cancel()
            self._export_worker.wait(3000)
        if self._load_worker is not None and self._load_worker.isRunning():
            self._load_worker.request_cancel()
            self._load_worker.wait(3000)
        self.canvas.close_caches()
        super().closeEvent(event)

    def _toggle_lang(self) -> None:
        self._lang = "vi" if self._lang == "en" else "en"
        self._retranslate()

    def _retranslate(self) -> None:
        self.setWindowTitle(tr(self._lang, "app_title"))
        self.btn_open_pdf.setText(tr(self._lang, "open_pdf"))
        self.btn_add_folder.setText(tr(self._lang, "add_folder"))
        self.view_buttons["original"].setText(tr(self._lang, "view_original"))
        self.view_buttons["highlight"].setText(tr(self._lang, "view_highlight"))
        self.view_buttons["cleaned"].setText(tr(self._lang, "view_cleaned"))
        self.btn_lang.setText(self._lang.upper())
        if self.updater.latest_release is not None and self.btn_update.isVisible():
            self.btn_update.setText(
                tr(self._lang, "update_pill", version=f"v{self.updater.latest_release.version}")
            )
            self.btn_update.setToolTip(tr(self._lang, "update_pill_tip"))
        self.btn_fit.setText(tr(self._lang, "fit"))
        self.btn_banner_cancel.setText(tr(self._lang, "cancel_pick"))
        self.lbl_status.setText(tr(self._lang, "status_ready"))
        self.left_panel.retranslate(self._lang)
        self.inspector.retranslate(self._lang)
        self._update_active_page_readouts()
        self._update_export_count()

    # ---- Drag & Drop + File Loading ----
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        paths: List[str] = []
        for url in event.mimeData().urls():
            p = Path(url.toLocalFile())
            if p.is_file() and p.suffix.lower() == ".pdf":
                paths.append(str(p))
            elif p.is_dir():
                paths.extend(str(f) for f in sorted(p.glob("*.pdf")))
        if paths:
            self.load_pdf_paths(paths, async_mode=True)

    def _on_open_pdfs(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, tr(self._lang, "open_pdf"), "", "PDF Drawings (*.pdf)"
        )
        if files:
            self.load_pdf_paths(files, async_mode=True)

    def _on_add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr(self._lang, "add_folder"))
        if folder:
            pdfs = [str(p) for p in sorted(Path(folder).glob("*.pdf"))]
            if pdfs:
                self.load_pdf_paths(pdfs, async_mode=True)

    def load_pdf_paths(self, pdf_paths: List[str], async_mode: bool = False) -> None:
        if not pdf_paths:
            return
        if not async_mode:
            all_pages: List[PageConfig] = []
            errors: List[Tuple[str, str]] = []
            for path in pdf_paths:
                try:
                    all_pages.extend(analyze_pdf(path))
                except Exception as exc:
                    errors.append((path, str(exc)))
            self._commit_loaded_pages(all_pages, errors)
            return

        if self._load_worker is not None and self._load_worker.isRunning():
            return

        first_name = Path(pdf_paths[0]).name
        detail = first_name if len(pdf_paths) == 1 else f"{len(pdf_paths)} PDF files"
        self._begin_task_progress(
            source="load",
            title=tr(self._lang, "task_load_title"),
            short_title="PDF",
            detail=detail,
            cancellable=True,
        )
        self._load_worker = _LoadPdfWorker(pdf_paths, parent=self)
        self._load_worker.progress.connect(self._on_load_progress)
        self._load_worker.loaded.connect(self._on_load_finished)
        self._load_worker.cancelled.connect(self._on_load_cancelled)
        self._load_worker.start()

    def _on_load_progress(self, frac: float, detail: str) -> None:
        self._update_task_progress("load", frac, detail)

    def _on_load_finished(
        self, pages: List[PageConfig], errors: List[Tuple[str, str]]
    ) -> None:
        self._load_worker = None
        self._commit_loaded_pages(pages, errors)
        elapsed_str = format_duration(self._eta.elapsed_sec)
        self._finish_task_progress(
            source="load",
            title=tr(self._lang, "task_load_title"),
            detail=f"{len(pages)} page(s) ready",
            short_summary=f"Loaded {len(pages)}p",
            auto_hide_ms=1300,
            right_text=tr(self._lang, "task_done", elapsed=elapsed_str),
        )

    def _on_load_cancelled(self) -> None:
        self._load_worker = None
        self._finish_task_progress(
            source="load",
            title=tr(self._lang, "task_cancelled"),
            detail="",
            short_summary=tr(self._lang, "task_cancelled"),
            auto_hide_ms=1100,
            is_cancelled=True,
        )

    def _commit_loaded_pages(
        self, analyzed: List[PageConfig], errors: List[Tuple[str, str]]
    ) -> None:
        for path, err in errors:
            QMessageBox.warning(self, "PDF Load Error", f"{path}\n{err}")

        first_new_id: Optional[str] = None
        for pc in analyzed:
            if pc.page_id not in self._pages_by_id:
                self._pages.append(pc)
                self._pages_by_id[pc.page_id] = pc
                if first_new_id is None:
                    first_new_id = pc.page_id
                # Auto-open up to 4 initial tabs for quick multi-tab navigation
                if len(self._open_tabs) < 4:
                    self._open_tabs.append(pc.page_id)

        self._rebuild_tab_bar()
        if first_new_id is not None:
            self.open_page_tab(first_new_id)
        else:
            self._rebuild_sidebar()
        self._update_export_count()

    def _on_splitter_moved(self, _pos: int, _index: int) -> None:
        sizes = self.main_splitter.sizes()
        if sizes and sizes[0] >= 210:
            self._ui_settings.setValue("ui/left_sidebar_width", sizes[0])

    # ---- Multi-Tab Project Management ----
    def _save_current_tab_camera(self) -> None:
        if self._active_page_id is not None:
            self._tab_cameras[self._active_page_id] = self.canvas.get_camera_state()

    def _tab_label(self, pc: PageConfig) -> str:
        tag = "⚠ SCAN" if pc.is_scan else f"1:{pc.scale.scale_denominator:g}"
        return f"{pc.short_tab_title}  [{tag}]"

    def _make_tab_close_button(self, page_id: str) -> QWidget:
        wrap = QWidget()
        wrap.setStyleSheet("background: transparent;")
        wl = QHBoxLayout(wrap)
        wl.setContentsMargins(6, 0, 4, 0)
        wl.setSpacing(0)
        btn = CloseIconButton(object_name="tabCloseBtn")
        btn.setToolTip(tr(self._lang, "close_tab_tip"))
        btn.clicked.connect(lambda _=False, pid=page_id: self._close_tab_by_id(pid))
        wl.addWidget(btn)
        return wrap

    def _close_tab_by_id(self, page_id: str) -> None:
        for i in range(self.tab_bar.count()):
            if self.tab_bar.tabData(i) == page_id:
                self._on_tab_close_requested(i)
                return

    def _on_tab_moved(self, _from_idx: int, _to_idx: int) -> None:
        if self._syncing_tabs:
            return
        self._open_tabs = [
            self.tab_bar.tabData(i)
            for i in range(self.tab_bar.count())
            if self.tab_bar.tabData(i)
        ]

    def _rebuild_tab_bar(self) -> None:
        self._syncing_tabs = True
        while self.tab_bar.count() > 0:
            self.tab_bar.removeTab(0)
        for pid in self._open_tabs:
            pc = self._pages_by_id.get(pid)
            if pc is None:
                continue
            idx = self.tab_bar.addTab(self._tab_label(pc))
            self.tab_bar.setTabData(idx, pid)
            self.tab_bar.setTabToolTip(idx, f"{pc.pdf_path} (Page {pc.page_index + 1})")
            self.tab_bar.setTabButton(
                idx, QTabBar.ButtonPosition.RightSide, self._make_tab_close_button(pid)
            )
        if self._active_page_id in self._open_tabs:
            self.tab_bar.setCurrentIndex(self._open_tabs.index(self._active_page_id))
        self._syncing_tabs = False

    def _refresh_tab_titles(self) -> None:
        for i in range(self.tab_bar.count()):
            pid = self.tab_bar.tabData(i)
            pc = self._pages_by_id.get(pid)
            if pc is not None:
                self.tab_bar.setTabText(i, self._tab_label(pc))

    def open_page_tab(self, page_id: str) -> None:
        pc = self._pages_by_id.get(page_id)
        if pc is None:
            return
        if self._active_page_id and self._active_page_id != page_id:
            self._save_current_tab_camera()

        if page_id not in self._open_tabs:
            self._open_tabs.append(page_id)
            self._rebuild_tab_bar()

        self._active_page_id = page_id
        self._syncing_tabs = True
        self.tab_bar.setCurrentIndex(self._open_tabs.index(page_id))
        self._syncing_tabs = False

        saved_cam = self._tab_cameras.get(page_id)
        self.canvas.set_page(pc, camera=saved_cam)
        if saved_cam is not None:
            self._sync_view_buttons(saved_cam.view_mode)
        self.inspector.bind_page(pc)
        self.inspector.set_pick_active(False)
        self._rebuild_sidebar()
        self._update_active_page_readouts()

    def _on_tab_current_changed(self, index: int) -> None:
        if self._syncing_tabs:
            return
        if index < 0 or index >= self.tab_bar.count():
            self._active_page_id = None
            self.canvas.set_page(None)
            self.inspector.bind_page(None)
            self._rebuild_sidebar()
            self._update_active_page_readouts()
            return
        pid = self.tab_bar.tabData(index)
        if pid and pid != self._active_page_id:
            self.open_page_tab(pid)

    def _on_tab_close_requested(self, index: int) -> None:
        if index < 0 or index >= self.tab_bar.count():
            return
        pid = self.tab_bar.tabData(index)
        if pid == self._active_page_id:
            self._save_current_tab_camera()
        if pid in self._open_tabs:
            self._open_tabs.remove(pid)
        self._rebuild_tab_bar()

        if self._open_tabs:
            next_idx = min(index, len(self._open_tabs) - 1)
            self.open_page_tab(self._open_tabs[next_idx])
        else:
            self._active_page_id = None
            self.canvas.set_page(None)
            self.inspector.bind_page(None)
            self._rebuild_sidebar()
            self._update_active_page_readouts()

    def _remove_pages(self, page_ids: Sequence[str], status_msg: str) -> None:
        """Completely remove pages from workspace, close their tabs, and purge all RAM/file caches."""
        if self._export_worker is not None and self._export_worker.isRunning():
            return
        pid_set = {pid for pid in page_ids if pid in self._pages_by_id}
        if not pid_set:
            return

        affected_paths = {self._pages_by_id[pid].pdf_path for pid in pid_set}
        was_active = self._active_page_id in pid_set
        prev_tab_idx = 0
        if was_active and self._active_page_id in self._open_tabs:
            prev_tab_idx = self._open_tabs.index(self._active_page_id)

        self._pages = [p for p in self._pages if p.page_id not in pid_set]
        for pid in pid_set:
            self._pages_by_id.pop(pid, None)
            self._tab_cameras.pop(pid, None)
        self._open_tabs = [pid for pid in self._open_tabs if pid not in pid_set]

        remaining_paths = {p.pdf_path for p in self._pages}
        paths_to_close = [p for p in affected_paths if p not in remaining_paths]

        # Clear active page reference BEFORE evicting/switching so removed camera is never re-saved
        if was_active:
            self._active_page_id = None

        self.canvas.evict_pages_cache(list(pid_set), close_pdf_paths=paths_to_close)
        self._rebuild_tab_bar()

        if was_active:
            if self._open_tabs:
                next_idx = min(prev_tab_idx, len(self._open_tabs) - 1)
                self.open_page_tab(self._open_tabs[next_idx])
            else:
                self.canvas.set_page(None)
                self.inspector.bind_page(None)
                self.inspector.set_pick_active(False)
                self._rebuild_sidebar()
                self._update_active_page_readouts()
        else:
            self._rebuild_sidebar()
            self._update_active_page_readouts()

        self._update_export_count()
        self.lbl_status.setText(status_msg)

    def _on_close_file_requested(self, pdf_path: str) -> None:
        pids = [p.page_id for p in self._pages if p.pdf_path == pdf_path]
        if not pids:
            return
        msg = tr(self._lang, "status_closed_file", name=Path(pdf_path).name)
        self._remove_pages(pids, msg)

    def _on_close_page_requested(self, page_id: str) -> None:
        if page_id not in self._pages_by_id:
            return
        self._remove_pages([page_id], tr(self._lang, "status_closed_page"))

    def _on_close_all_files(self) -> None:
        if not self._pages:
            return
        pids = [p.page_id for p in self._pages]
        self._remove_pages(pids, tr(self._lang, "status_closed_all"))

    def _show_add_tab_menu(self) -> None:
        menu = QMenu(self)
        closed_pages = [p for p in self._pages if p.page_id not in self._open_tabs]
        if not closed_pages:
            act = menu.addAction(tr(self._lang, "all_tabs_open"))
            act.setEnabled(False)
        else:
            for pc in closed_pages:
                act = menu.addAction(f"{pc.short_tab_title} · {pc.sheet_name}")
                act.triggered.connect(lambda _=False, pid=pc.page_id: self.open_page_tab(pid))
        menu.exec(self.btn_add_tab.mapToGlobal(self.btn_add_tab.rect().bottomLeft()))

    def _rebuild_sidebar(self) -> None:
        self.left_panel.rebuild(self._pages, self._active_page_id, set(self._open_tabs))

    # ---- View Mode & Controls ----
    def _sync_view_buttons(self, mode: str) -> None:
        for m, btn in self.view_buttons.items():
            btn.setProperty("active", m == mode)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _set_view_mode(self, mode: str) -> None:
        self._sync_view_buttons(mode)
        self.canvas.set_view_mode(mode)
        self._save_current_tab_camera()

    def _active_page(self) -> Optional[PageConfig]:
        if self._active_page_id is None:
            return None
        return self._pages_by_id.get(self._active_page_id)

    def _on_hatch_changed(self) -> None:
        self.canvas.invalidate_cleaned_preview(self._active_page())
        self._update_active_page_readouts()

    def _on_scale_changed(self) -> None:
        self._refresh_tab_titles()
        self._rebuild_sidebar()
        self._update_active_page_readouts()

    def _apply_scale_to_all(self) -> None:
        pc = self._active_page()
        if pc is None:
            return
        for other in self._pages:
            if not other.is_scan:
                other.scale = pc.scale.clone()
        self._refresh_tab_titles()
        self._rebuild_sidebar()
        self._update_active_page_readouts()

    def _apply_hatch_to_all(self) -> None:
        pc = self._active_page()
        if pc is None:
            return
        for other in self._pages:
            other.hatch = pc.hatch.clone()
            self.canvas.invalidate_cleaned_preview(other)
        self._update_active_page_readouts()

    def _toggle_pick_mode(self) -> None:
        pc = self._active_page()
        if pc is None or pc.is_scan:
            return
        if self.inspector.btn_pick2.property("active"):
            self._cancel_pick_mode()
        else:
            self.inspector.set_pick_active(True)
            self.canvas.start_pick_mode()

    def _on_escape_pressed(self) -> None:
        if self.canvas.is_pick_active() or self.inspector.btn_pick2.property("active"):
            self._cancel_pick_mode()

    def _cancel_pick_mode(self) -> None:
        self.canvas.cancel_pick_mode()
        self.inspector.set_pick_active(False)
        self._update_active_page_readouts()

    def _on_pick_step_changed(self, step: int) -> None:
        accent = "#3b84d4" if self._dark_theme else "#2f75c3"
        if step == 1:
            self.lbl_banner.setText(tr(self._lang, "pick_step1"))
            self.lbl_banner.setStyleSheet(f"color: {accent}; font-weight: 600;")
            self.btn_banner_cancel.setVisible(True)
        elif step == 2:
            self.lbl_banner.setText(tr(self._lang, "pick_step2"))
            self.lbl_banner.setStyleSheet(f"color: {accent}; font-weight: 600;")
            self.btn_banner_cancel.setVisible(True)
        else:
            self.btn_banner_cancel.setVisible(False)
            self._update_active_page_readouts()

    def _on_two_points_picked(self, paper_dist_mm: float) -> None:
        pc = self._active_page()
        if pc is None:
            return
        dlg = PickScaleDialog(
            paper_dist_mm=paper_dist_mm,
            unit=pc.scale.unit,
            current_scale=pc.scale.scale_denominator,
            lang=self._lang,
            paper_dist_pt=self.canvas.last_picked_dist_pt(),
            parent=self,
        )
        if dlg.exec() == PickScaleDialog.DialogCode.Accepted and dlg.calculated_scale:
            pc.scale.scale_denominator = dlg.calculated_scale
            pc.scale.exact_pt_to_mm = dlg.exact_pt_to_mm
            pc.scale.calibrated_by_2pt = True
            self._cancel_pick_mode()
            self.inspector.bind_page(pc)
            self._on_scale_changed()
        elif dlg.repick_requested:
            self.canvas.start_pick_mode()
        else:
            self._cancel_pick_mode()

    def _on_auto_scale_grid(self) -> None:
        pc = self._active_page()
        if pc is None or pc.is_scan:
            return
        if self.canvas.is_pick_active():
            self._cancel_pick_mode()
        self.canvas.request_grid_detection()

    def _on_grid_detection_ready(self, page_id: str, result) -> None:
        pc = self._active_page()
        if pc is None or pc.page_id != page_id:
            return
        self.canvas.set_grid_overlay(result if result.grids else None)
        dlg = GridAutoScaleDialog(result=result, lang=self._lang, parent=self)
        accepted = dlg.exec() == GridAutoScaleDialog.DialogCode.Accepted
        self.canvas.set_grid_overlay(None)
        if accepted and dlg.selected_scale:
            pc.scale.scale_denominator = dlg.selected_scale
            pc.scale.exact_pt_to_mm = dlg.selected_exact_pt_to_mm
            pc.scale.calibrated_by_2pt = True
            self.inspector.bind_page(pc)
            self._on_scale_changed()
        elif dlg.pick_2_points_requested:
            self.inspector.set_pick_active(True)
            self.canvas.start_pick_mode()

    def _on_cursor_moved(self, cad_x: float, cad_y: float) -> None:
        pc = self._active_page()
        if pc is None:
            return
        if pc.scale.unit == "m":
            self.lbl_coords.setText(f"X: {cad_x:.2f} m   Y: {cad_y:.2f} m")
        else:
            self.lbl_coords.setText(f"X: {cad_x:.1f} mm   Y: {cad_y:.1f} mm")

    def _on_zoom_changed(self, zoom: float) -> None:
        self.lbl_zoom.setText(f"{int(round(zoom * 100))}%")

    def _on_selection_changed(self) -> None:
        self._update_export_count()

    def _update_export_count(self) -> None:
        count = sum(1 for p in self._pages if p.selected)
        self.inspector.set_export_count(count)

    def _update_active_page_readouts(self) -> None:
        pc = self._active_page()
        if pc is None:
            self.lbl_sheet_info.setText("—")
            self.lbl_scale_status.setText("—")
            self.lbl_banner.setText(tr(self._lang, "no_tabs_desc"))
            self.lbl_banner.setStyleSheet("")
            self.lbl_hatch_badge.setText("")
            return

        self.lbl_sheet_info.setText(
            f"{pc.sheet_name} · {pc.width_mm:.0f}×{pc.height_mm:.0f} mm"
        )
        if pc.scale.exact_pt_to_mm is not None:
            self.lbl_scale_status.setText(
                f"1:{pc.scale.scale_denominator:.4f} Exact ({pc.scale.unit})"
            )
        else:
            self.lbl_scale_status.setText(
                f"1:{pc.scale.scale_denominator:g} ({pc.scale.unit})"
            )

        if pc.is_scan:
            self.lbl_banner.setText(tr(self._lang, "scan_warning"))
            self.lbl_banner.setStyleSheet("color: #f59e0b; font-weight: 600;")
            self.lbl_hatch_badge.setText("SCAN")
            return

        if not self.inspector.btn_pick2.property("active"):
            self.lbl_banner.setText(f"{Path(pc.pdf_path).name} — Page {pc.page_index + 1}")
            self.lbl_banner.setStyleSheet("")

        if not pc.hatch.enabled:
            self.lbl_hatch_badge.setText(tr(self._lang, "hatch_disabled"))
        else:
            marked = sum(
                1
                for item in pc.solid_fills
                if pc.hatch.should_remove_fill(
                    area_mm2=item.area_mm2,
                    min_dim_mm=item.min_dim_mm,
                    color_hex=item.color_hex,
                    is_white=item.is_white,
                    is_semi_transparent=item.is_semi_transparent,
                    for_dxf=False,
                )
            )
            self.lbl_hatch_badge.setText(tr(self._lang, "hatch_marked", count=marked))

    # ---- Unified Option 2 Emerald Progress & Real-Time ETA Controller ----
    def _format_eta_readout(self, include_elapsed: bool = True) -> str:
        rem = self._eta.estimate_remaining(self._active_task_frac)
        elapsed_str = format_duration(self._eta.elapsed_sec)
        if rem is None:
            est = tr(self._lang, "task_estimating")
            return f"{est} · {elapsed_str}" if include_elapsed else est
        eta_str = tr(self._lang, "task_eta_left", eta=format_duration(rem))
        return f"{eta_str} · {elapsed_str}" if include_elapsed else eta_str

    def _begin_task_progress(
        self,
        source: str,
        title: str,
        short_title: str,
        detail: str = "",
        cancellable: bool = True,
    ) -> None:
        # Never let quick preview updates override an active Export or PDF Load
        if source == "preview" and self._active_task_source in ("export", "load"):
            return
        self._hide_progress_timer.stop()
        self._eta.reset()
        self._active_task_source = source
        self._active_task_title = title
        self._active_task_short = short_title
        self._active_task_detail = detail
        self._active_task_frac = 0.02
        self._active_task_cancellable = cancellable
        self._refresh_running_progress_ui()
        if not self._eta_timer.isActive():
            self._eta_timer.start()

    def _update_task_progress(
        self, source: str, fraction: float, detail: str = "", title: Optional[str] = None
    ) -> None:
        if self._active_task_source != source:
            return
        self._active_task_frac = max(self._active_task_frac, min(1.0, float(fraction)))
        self._eta.update(self._active_task_frac)
        if detail:
            self._active_task_detail = detail
        if title:
            self._active_task_title = title
        self._refresh_running_progress_ui()

    def _refresh_running_progress_ui(self) -> None:
        if self._active_task_source is None:
            self._eta_timer.stop()
            return
        pill_eta = self._format_eta_readout(include_elapsed=True)
        bar_eta = self._format_eta_readout(include_elapsed=False)
        self.progress_pill.set_running(
            title=self._active_task_title,
            fraction=self._active_task_frac,
            detail=self._active_task_detail,
            eta_text=pill_eta,
            cancellable=self._active_task_cancellable,
            cancel_label=tr(self._lang, "task_cancel"),
        )
        self.status_progress.set_running(
            short_title=self._active_task_short,
            fraction=self._active_task_frac,
            eta_text=bar_eta,
        )

    def _finish_task_progress(
        self,
        source: str,
        title: str,
        detail: str,
        short_summary: str,
        auto_hide_ms: int = 1400,
        is_cancelled: bool = False,
        right_text: str = "",
    ) -> None:
        if source == "preview" and self._active_task_source in ("export", "load"):
            return
        self._eta_timer.stop()
        self._active_task_source = None
        self.progress_pill.set_finished(
            title=title,
            detail=detail,
            right_text=right_text or ("100%" if not is_cancelled else ""),
            is_cancelled=is_cancelled,
        )
        self.status_progress.set_finished(short_summary, is_cancelled=is_cancelled)
        self._hide_progress_timer.start(auto_hide_ms)

    def _hide_task_progress(self) -> None:
        if self._active_task_source is not None:
            return
        self.progress_pill.hide_pill()
        self.status_progress.hide_bar()

    def _cancel_active_task(self) -> None:
        src = self._active_task_source
        if src == "export" and self._export_worker is not None and self._export_worker.isRunning():
            self._export_worker.request_cancel()
        elif src == "load" and self._load_worker is not None and self._load_worker.isRunning():
            self._load_worker.request_cancel()
        elif src == "preview":
            self.canvas.cancel_preview_task()

    # ---- Thin Lines View-Only Toggle ----
    def _on_thin_lines_toggled(self, enabled: bool) -> None:
        self.canvas.set_thin_lines(enabled)

    def _toggle_thin_lines_shortcut(self) -> None:
        self.inspector.chk_thin_lines.setChecked(
            not self.inspector.chk_thin_lines.isChecked()
        )

    # ---- Preview View-Mode Switching Progress (Original / Highlight / Cleaned / DPI / Thin Lines) ----
    def _preview_kind_titles(self, kind: str) -> Tuple[str, str]:
        dpi = self.canvas.get_preview_dpi()
        if kind == "cleaned":
            return (tr(self._lang, "task_view_cleaned"), tr(self._lang, "view_cleaned"))
        if kind == "highlight":
            return (tr(self._lang, "task_view_highlight"), tr(self._lang, "view_highlight"))
        if kind == "dpi":
            return (tr(self._lang, "task_dpi_render", dpi=dpi), f"{dpi} DPI")
        if kind == "thin_on":
            return (tr(self._lang, "task_thin_on"), "Thin Lines")
        if kind == "thin_off":
            return (tr(self._lang, "task_thin_off"), "Lineweights")
        if kind == "osnap":
            return (tr(self._lang, "task_osnap_index"), "Osnap")
        if kind == "grid":
            return (tr(self._lang, "task_grid_detect"), "Grid")
        return (tr(self._lang, "task_view_original"), tr(self._lang, "view_original"))

    def _on_preview_task_started(self, kind: str, detail: str, cancellable: bool) -> None:
        title, short = self._preview_kind_titles(kind)
        self._begin_task_progress(
            source="preview",
            title=title,
            short_title=short,
            detail=detail,
            cancellable=cancellable,
        )

    def _on_preview_task_progress(self, frac: float, detail: str) -> None:
        self._update_task_progress("preview", frac, detail)

    def _on_preview_task_finished(
        self, kind: str, was_cached: bool, highlight_count: int
    ) -> None:
        dpi = self.canvas.get_preview_dpi()
        elapsed_str = format_duration(self._eta.elapsed_sec) if not was_cached else "Instant"
        if kind == "cleaned":
            title = tr(self._lang, "view_cleaned")
            detail = tr(
                self._lang,
                "task_ready_cleaned_cached" if was_cached else "task_ready_cleaned",
                dpi=dpi,
            )
            short = tr(self._lang, "view_cleaned")
        elif kind == "highlight":
            title = tr(self._lang, "view_highlight")
            detail = tr(self._lang, "task_ready_highlight", count=highlight_count)
            short = f"{tr(self._lang, 'view_highlight')} ({highlight_count})"
        elif kind == "dpi":
            title = f"{dpi} DPI"
            detail = tr(self._lang, "task_ready_original", dpi=dpi)
            short = f"{dpi} DPI"
        elif kind == "thin_on":
            title = "Thin Lines ON"
            detail = tr(self._lang, "task_ready_thin_on", dpi=dpi)
            short = "Thin Lines ON"
        elif kind == "thin_off":
            title = "Thin Lines OFF"
            detail = tr(self._lang, "task_ready_thin_off", dpi=dpi)
            short = "Thin Lines OFF"
        elif kind == "osnap":
            title = "Osnap"
            detail = tr(self._lang, "task_ready_osnap", count=highlight_count)
            short = "Osnap Ready"
        elif kind == "grid":
            title = "Grid"
            detail = tr(self._lang, "task_ready_grid", count=highlight_count)
            short = f"Grid ({highlight_count})"
        else:
            title = tr(self._lang, "view_original")
            detail = tr(
                self._lang,
                "task_ready_original_cached" if was_cached else "task_ready_original",
                dpi=dpi,
            )
            short = tr(self._lang, "view_original")

        right_text = "Cached" if was_cached else tr(self._lang, "task_done", elapsed=elapsed_str)
        self._finish_task_progress(
            source="preview",
            title=title,
            detail=detail,
            short_summary=short,
            auto_hide_ms=950 if was_cached else 1350,
            right_text=right_text,
        )

    def _on_preview_task_cancelled(self) -> None:
        self._finish_task_progress(
            source="preview",
            title=tr(self._lang, "task_cancelled"),
            detail="",
            short_summary=tr(self._lang, "task_cancelled"),
            auto_hide_ms=1000,
            is_cancelled=True,
        )

    def _on_view_mode_reverted(self, mode: str) -> None:
        self._sync_view_buttons(mode)
        self._save_current_tab_camera()

    # ---- Background Batch Export ----
    def _start_export(self) -> None:
        selected = [p for p in self._pages if p.selected]
        if not selected:
            return
        options = self.inspector.get_export_options()
        if not options.export_clean_pdf and not options.export_dxf:
            return

        # Prompt user to choose/confirm export destination folder if enabled
        if self.inspector.should_ask_export_dir():
            start_dir = options.output_dir or str(Path(selected[0].pdf_path).parent)
            chosen = QFileDialog.getExistingDirectory(
                self, tr(self._lang, "choose_export_title"), start_dir
            )
            if not chosen:
                return
            self.inspector.set_output_dir(chosen)
            options.output_dir = chosen

        self._last_export_dir = options.output_dir or str(Path(selected[0].pdf_path).parent)

        self.inspector.btn_export.setEnabled(False)
        self.inspector.progress_bar.setVisible(False)
        self.inspector.lbl_progress.setVisible(False)

        self._begin_task_progress(
            source="export",
            title=tr(self._lang, "task_export_title"),
            short_title="Export",
            detail=f"{len(selected)} page(s)",
            cancellable=True,
        )

        self._export_worker = _ExportWorker(selected, options, parent=self)
        self._export_worker.detailed_progress.connect(self._on_export_progress)
        self._export_worker.finished_reports.connect(self._on_export_finished)
        self._export_worker.cancelled.connect(self._on_export_cancelled)
        self._export_worker.start()

    def _on_export_progress(self, fraction: float, detail: str) -> None:
        self._update_task_progress("export", fraction, detail)

    def _on_export_cancelled(self) -> None:
        self._export_worker = None
        self._update_export_count()
        self._finish_task_progress(
            source="export",
            title=tr(self._lang, "task_cancelled"),
            detail="",
            short_summary=tr(self._lang, "task_cancelled"),
            auto_hide_ms=1400,
            is_cancelled=True,
        )

    def _on_export_finished(self, reports: List[ExportPageReport]) -> None:
        self._export_worker = None
        self._update_export_count()

        elapsed_str = format_duration(self._eta.elapsed_sec)
        total_hatches = sum(r.hatches_removed for r in reports)
        self._finish_task_progress(
            source="export",
            title=tr(self._lang, "export_done_title"),
            detail=f"{len(reports)} file(s) · {total_hatches:,} solid hatches removed",
            short_summary=tr(self._lang, "export_done_title"),
            auto_hide_ms=2200,
            right_text=tr(self._lang, "task_done", elapsed=elapsed_str),
        )

        lines: List[str] = []
        open_dir: Optional[str] = getattr(self, "_last_export_dir", None)
        for rep in reports:
            name = Path(rep.source_pdf).name
            if rep.error:
                lines.append(f"✕ {name}: ERROR — {rep.error}")
                continue
            lines.append(f"✓ {name} ({rep.hatches_removed} solid hatches removed)")
            if rep.clean_pdf_path:
                lines.append(f"   PDF: {rep.clean_pdf_path}")
                open_dir = open_dir or str(Path(rep.clean_pdf_path).parent)
            for dxf in rep.dxf_paths:
                lines.append(f"   DXF: {dxf}")
                open_dir = open_dir or str(Path(dxf).parent)
            for warn in rep.warnings:
                lines.append(f"   ⚠ {warn}")

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(tr(self._lang, "export_done_title"))
        box.setText("\n".join(lines))
        btn_open = None
        if open_dir and Path(open_dir).is_dir():
            btn_open = box.addButton(
                tr(self._lang, "open_output_folder"), QMessageBox.ButtonRole.ActionRole
            )
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if btn_open is not None and box.clickedButton() == btn_open and open_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(open_dir))
