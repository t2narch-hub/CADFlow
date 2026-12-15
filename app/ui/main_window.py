"""Main Antigravity-styled Multi-Tab Studio Window for CADFlow."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from app.core.batch_runner import run_export_batch
from app.core.pdf_analyzer import analyze_pdf
from app.i18n import tr
from app.models import ExportOptions, ExportPageReport, PageConfig
from app.ui.panels import FilesPagesPanel, InspectorPanel, PickScaleDialog
from app.ui.pdf_canvas import CameraState, PdfPreviewCanvas
from app.ui.theme import build_palette, build_stylesheet


class _ExportWorker(QThread):
    progress = Signal(int, int, str)
    finished_reports = Signal(list)

    def __init__(
        self, pages: List[PageConfig], options: ExportOptions, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._pages = pages
        self._options = options

    def run(self) -> None:
        reports = run_export_batch(
            self._pages,
            self._options,
            progress_cb=lambda cur, tot, name: self.progress.emit(cur, tot, name),
        )
        self.finished_reports.emit(reports)


class MainWindow(QMainWindow):
    """CADFlow 3-Panel Studio Window with Multi-Tab Project Workspace."""

    def __init__(self, initial_pdfs: Optional[List[str]] = None) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self.resize(1380, 840)

        self._lang: str = "en"
        self._dark_theme: bool = True

        self._pages: List[PageConfig] = []
        self._pages_by_id: Dict[str, PageConfig] = {}
        self._open_tabs: List[str] = []  # ordered list of page_ids
        self._active_page_id: Optional[str] = None
        self._tab_cameras: Dict[str, CameraState] = {}
        self._syncing_tabs: bool = False
        self._export_worker: Optional[_ExportWorker] = None

        self._build_ui()
        self._apply_theme()
        self._retranslate()

        # Global Escape shortcut cancels Pick 2 Points immediately regardless of focus
        self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc_shortcut.activated.connect(self._on_escape_pressed)

        if initial_pdfs:
            self.load_pdf_paths(initial_pdfs)

    def _build_ui(self) -> None:
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # ---- TOP STUDIO HEADER BAR ----
        header = QFrame()
        header.setObjectName("topHeader")
        header.setFixedHeight(48)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 6, 12, 6)
        hl.setSpacing(8)

        brand = QLabel("CADFlow")
        brand.setStyleSheet("font-size: 14px; font-weight: 700; letter-spacing: -0.2px;")
        ver_badge = QLabel("v1.0")
        ver_badge.setObjectName("mutedLabel")
        ver_badge.setStyleSheet("font-family: Consolas, monospace;")

        self.btn_open_pdf = QPushButton()
        self.btn_open_pdf.clicked.connect(self._on_open_pdfs)
        self.btn_add_folder = QPushButton()
        self.btn_add_folder.setObjectName("ghostBtn")
        self.btn_add_folder.clicked.connect(self._on_add_folder)

        hl.addWidget(brand)
        hl.addWidget(ver_badge)
        hl.addSpacing(8)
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

        self.btn_theme = QPushButton("Dark")
        self.btn_theme.clicked.connect(self._toggle_theme)
        self.btn_lang = QPushButton("EN")
        self.btn_lang.setStyleSheet("font-family: Consolas, monospace; font-weight: 700;")
        self.btn_lang.clicked.connect(self._toggle_lang)
        hl.addWidget(self.btn_theme)
        hl.addWidget(self.btn_lang)

        root_layout.addWidget(header)

        # ---- MAIN 3-PANEL BODY ----
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # Left Sidebar
        self.left_panel = FilesPagesPanel()
        self.left_panel.page_clicked.connect(self.open_page_tab)
        self.left_panel.selection_changed.connect(self._on_selection_changed)
        body.addWidget(self.left_panel)

        # Center Workspace: Multi-Tab Bar + Canvas + Floating HUD Bar
        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(0)

        # Multi-tab bar strip
        tab_strip = QFrame()
        tab_strip.setObjectName("tabStripBar")
        tab_strip.setFixedHeight(36)
        tl = QHBoxLayout(tab_strip)
        tl.setContentsMargins(0, 0, 6, 0)
        tl.setSpacing(0)

        self.tab_bar = QTabBar()
        self.tab_bar.setTabsClosable(True)
        self.tab_bar.setMovable(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setElideMode(Qt.TextElideMode.ElideRight)
        self.tab_bar.currentChanged.connect(self._on_tab_current_changed)
        self.tab_bar.tabCloseRequested.connect(self._on_tab_close_requested)
        tl.addWidget(self.tab_bar, 1)

        self.btn_add_tab = QPushButton("+")
        self.btn_add_tab.setObjectName("addTabBtn")
        self.btn_add_tab.setFixedSize(26, 26)
        self.btn_add_tab.clicked.connect(self._show_add_tab_menu)
        tl.addWidget(self.btn_add_tab)

        center_layout.addWidget(tab_strip)

        # Top info banner (Pick 2 points / Scan warning / Hatch count)
        self.banner_frame = QFrame()
        self.banner_frame.setObjectName("topHeader")
        bl = QHBoxLayout(self.banner_frame)
        bl.setContentsMargins(12, 5, 12, 5)
        self.lbl_banner = QLabel()
        self.btn_banner_cancel = QPushButton()
        self.btn_banner_cancel.setVisible(False)
        self.btn_banner_cancel.clicked.connect(self._cancel_pick_mode)
        self.lbl_hatch_badge = QLabel()
        self.lbl_hatch_badge.setObjectName("mutedLabel")
        bl.addWidget(self.lbl_banner)
        bl.addWidget(self.btn_banner_cancel)
        bl.addStretch()
        bl.addWidget(self.lbl_hatch_badge)
        center_layout.addWidget(self.banner_frame)

        # Interactive Vector PDF Canvas
        self.canvas = PdfPreviewCanvas()
        self.canvas.cursor_moved.connect(self._on_cursor_moved)
        self.canvas.zoom_changed.connect(self._on_zoom_changed)
        self.canvas.two_points_picked.connect(self._on_two_points_picked)
        self.canvas.pick_step_changed.connect(self._on_pick_step_changed)
        center_layout.addWidget(self.canvas, 1)

        # Bottom Canvas HUD Strip (Sheet Info / Preview DPI / Zoom / Fit)
        hud_bar = QFrame()
        hud_bar.setObjectName("statusBarFrame")
        hud_bar.setFixedHeight(36)
        hudl = QHBoxLayout(hud_bar)
        hudl.setContentsMargins(12, 4, 12, 4)
        hudl.setSpacing(6)

        self.lbl_sheet_info = QLabel("—")
        self.lbl_sheet_info.setStyleSheet("font-family: Consolas, monospace;")
        hudl.addWidget(self.lbl_sheet_info)
        hudl.addStretch()

        self.combo_dpi = QComboBox()
        self.combo_dpi.setFixedHeight(26)
        self.combo_dpi.setFixedWidth(92)
        for dpi in (150, 300, 450):
            self.combo_dpi.addItem(f"{dpi} DPI", dpi)
        self.combo_dpi.setCurrentIndex(1)  # Default 300 DPI
        self.combo_dpi.currentIndexChanged.connect(self._on_dpi_changed)
        hudl.addWidget(self.combo_dpi)

        btn_zout = QPushButton("−")
        btn_zout.setFixedSize(26, 26)
        btn_zout.clicked.connect(lambda: self.canvas.zoom_by(1 / 1.25))
        self.lbl_zoom = QLabel("100%")
        self.lbl_zoom.setStyleSheet("font-family: Consolas, monospace; min-width: 46px;")
        self.lbl_zoom.setAlignment(Qt.AlignmentFlag.AlignCenter)
        btn_zin = QPushButton("+")
        btn_zin.setFixedSize(26, 26)
        btn_zin.clicked.connect(lambda: self.canvas.zoom_by(1.25))
        self.btn_fit = QPushButton()
        self.btn_fit.setFixedHeight(26)
        self.btn_fit.clicked.connect(self.canvas.fit_to_view)

        hudl.addWidget(btn_zout)
        hudl.addWidget(self.lbl_zoom)
        hudl.addWidget(btn_zin)
        hudl.addWidget(self.btn_fit)
        center_layout.addWidget(hud_bar)

        body.addWidget(center, 1)

        # Right Inspector Panel
        self.inspector = InspectorPanel()
        self.inspector.hatch_changed.connect(self._on_hatch_changed)
        self.inspector.scale_changed.connect(self._on_scale_changed)
        self.inspector.pick_2_points_clicked.connect(self._toggle_pick_mode)
        self.inspector.apply_scale_all_clicked.connect(self._apply_scale_to_all)
        self.inspector.apply_hatch_all_clicked.connect(self._apply_hatch_to_all)
        self.inspector.export_clicked.connect(self._start_export)
        body.addWidget(self.inspector)

        root_layout.addLayout(body, 1)

        # ---- BOTTOM STATUS BAR ----
        status = QFrame()
        status.setObjectName("statusBarFrame")
        status.setFixedHeight(28)
        stl = QHBoxLayout(status)
        stl.setContentsMargins(12, 2, 12, 2)
        self.lbl_status = QLabel()
        self.lbl_status.setObjectName("mutedLabel")
        self.lbl_coords = QLabel("X: 0.0 mm   Y: 0.0 mm")
        self.lbl_coords.setStyleSheet("font-family: Consolas, monospace;")
        self.lbl_scale_status = QLabel("1:100 (mm)")
        self.lbl_scale_status.setStyleSheet("font-family: Consolas, monospace; font-weight: 600;")
        stl.addWidget(self.lbl_status)
        stl.addStretch()
        stl.addWidget(self.lbl_coords)
        stl.addSpacing(14)
        stl.addWidget(self.lbl_scale_status)
        root_layout.addWidget(status)

        self.setCentralWidget(root)

    # ---- Theme & Localization ----
    def _apply_theme(self) -> None:
        app = QApplication.instance()
        if app is not None:
            app.setPalette(build_palette(self._dark_theme))
            app.setStyleSheet(build_stylesheet(self._dark_theme))
        self.canvas.set_dark_theme(self._dark_theme)
        self.btn_theme.setText("Dark" if self._dark_theme else "Light")

    def _on_dpi_changed(self) -> None:
        dpi = self.combo_dpi.currentData()
        if dpi is not None:
            self.canvas.set_preview_dpi(int(dpi))

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self.canvas.close_caches()
        super().closeEvent(event)

    def _toggle_theme(self) -> None:
        self._dark_theme = not self._dark_theme
        self._apply_theme()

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
            self.load_pdf_paths(paths)

    def _on_open_pdfs(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, tr(self._lang, "open_pdf"), "", "PDF Drawings (*.pdf)"
        )
        if files:
            self.load_pdf_paths(files)

    def _on_add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr(self._lang, "add_folder"))
        if folder:
            pdfs = [str(p) for p in sorted(Path(folder).glob("*.pdf"))]
            if pdfs:
                self.load_pdf_paths(pdfs)

    def load_pdf_paths(self, pdf_paths: List[str]) -> None:
        first_new_id: Optional[str] = None
        for path in pdf_paths:
            try:
                analyzed = analyze_pdf(path)
            except Exception as exc:
                QMessageBox.warning(self, "PDF Load Error", f"{path}\n{exc}")
                continue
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

    # ---- Multi-Tab Project Management ----
    def _save_current_tab_camera(self) -> None:
        if self._active_page_id is not None:
            self._tab_cameras[self._active_page_id] = self.canvas.get_camera_state()

    def _tab_label(self, pc: PageConfig) -> str:
        tag = "⚠ SCAN" if pc.is_scan else f"1:{pc.scale.scale_denominator:g}"
        return f"{pc.short_tab_title}  [{tag}]"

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
        if step == 1:
            self.lbl_banner.setText(tr(self._lang, "pick_step1"))
            self.lbl_banner.setStyleSheet("color: #6366f1; font-weight: 600;")
            self.btn_banner_cancel.setVisible(True)
        elif step == 2:
            self.lbl_banner.setText(tr(self._lang, "pick_step2"))
            self.lbl_banner.setStyleSheet("color: #6366f1; font-weight: 600;")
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
            parent=self,
        )
        if dlg.exec() == PickScaleDialog.DialogCode.Accepted and dlg.calculated_scale:
            pc.scale.scale_denominator = dlg.calculated_scale
            pc.scale.calibrated_by_2pt = True
            self._cancel_pick_mode()
            self.inspector.bind_page(pc)
            self._on_scale_changed()
        elif dlg.repick_requested:
            self.canvas.start_pick_mode()
        else:
            self._cancel_pick_mode()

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
        self._rebuild_sidebar()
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
        self.inspector.progress_bar.setVisible(True)
        self.inspector.progress_bar.setRange(0, max(len(selected), 1))
        self.inspector.progress_bar.setValue(0)
        self.inspector.lbl_progress.setVisible(True)

        self._export_worker = _ExportWorker(selected, options, parent=self)
        self._export_worker.progress.connect(self._on_export_progress)
        self._export_worker.finished_reports.connect(self._on_export_finished)
        self._export_worker.start()

    def _on_export_progress(self, current: int, total: int, filename: str) -> None:
        self.inspector.progress_bar.setMaximum(max(total, 1))
        self.inspector.progress_bar.setValue(current)
        self.inspector.lbl_progress.setText(
            f"{tr(self._lang, 'export_running', current=current, total=total)} {filename}"
        )

    def _on_export_finished(self, reports: List[ExportPageReport]) -> None:
        self.inspector.progress_bar.setVisible(False)
        self.inspector.lbl_progress.setVisible(False)
        self._update_export_count()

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
