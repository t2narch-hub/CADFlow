"""Offscreen PySide6 UI smoke tests covering multi-tab workspace, middle-click pan,
300 DPI default preview, Dark/Light Fusion palette, and export destination controls."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from app.ui.main_window import MainWindow
from tests.generate_sample_pdfs import generate_construction_sample_pdf


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    app.setStyle("Fusion")
    return app


def test_main_window_multitab_and_preview_modes(qapp, tmp_path: Path) -> None:
    pdf_path = generate_construction_sample_pdf(str(tmp_path / "A-101_ui_test.pdf"))
    win = MainWindow(initial_pdfs=[pdf_path])
    win.show()
    qapp.processEvents()

    # All 3 pages loaded and opened as tabs
    assert len(win._pages) == 3
    assert win.tab_bar.count() == 3

    # Default preview DPI must be 300 DPI
    assert win.canvas.get_preview_dpi() == 300
    assert win.combo_dpi.currentData() == 300

    # Test switching view modes (Original / Highlight / Cleaned) with Option 2 progress feedback
    win._set_view_mode("original")
    qapp.processEvents()
    assert win.progress_pill.isVisible() is True
    assert win.status_progress.isVisible() is True

    win._set_view_mode("highlight")
    qapp.processEvents()
    assert win.progress_pill.isVisible() is True

    win._set_view_mode("cleaned")
    # Wait up to 4s for async Cleaned stream surgery + 300 DPI QImage render to complete
    import time as _time
    deadline = _time.monotonic() + 4.0
    while win.canvas.is_preview_busy() and _time.monotonic() < deadline:
        qapp.processEvents()
        _time.sleep(0.02)
    qapp.processEvents()
    assert not win.canvas.is_preview_busy()
    assert win.progress_pill.progress_bar.value() == 1000
    assert win.status_progress.progress_bar.value() == 1000

    # Test Thin Lines view-only toggle (ON -> async render -> OFF)
    assert win.canvas.is_thin_lines() is False
    win.inspector.chk_thin_lines.setChecked(True)
    deadline = _time.monotonic() + 4.0
    while win.canvas.is_preview_busy() and _time.monotonic() < deadline:
        qapp.processEvents()
        _time.sleep(0.02)
    qapp.processEvents()
    assert win.canvas.is_thin_lines() is True
    assert not win.canvas.is_preview_busy()

    win._toggle_thin_lines_shortcut()
    deadline = _time.monotonic() + 4.0
    while win.canvas.is_preview_busy() and _time.monotonic() < deadline:
        qapp.processEvents()
        _time.sleep(0.02)
    qapp.processEvents()
    assert win.canvas.is_thin_lines() is False

    # Test middle-mouse-button pan (including while Pick 2 Points is active!)
    win.canvas.start_pick_mode()
    cam_before = win.canvas.get_camera_state()
    ev_press = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(100, 100),
        QPointF(100, 100),
        Qt.MouseButton.MiddleButton,
        Qt.MouseButton.MiddleButton,
        Qt.KeyboardModifier.NoModifier,
    )
    ev_move = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(160, 145),
        QPointF(160, 145),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.MiddleButton,
        Qt.KeyboardModifier.NoModifier,
    )
    ev_rel = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(160, 145),
        QPointF(160, 145),
        Qt.MouseButton.MiddleButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    win.canvas.mousePressEvent(ev_press)
    win.canvas.mouseMoveEvent(ev_move)
    win.canvas.mouseReleaseEvent(ev_rel)
    cam_after = win.canvas.get_camera_state()
    assert abs((cam_after.pan_x - cam_before.pan_x) - 60.0) < 1e-3
    assert abs((cam_after.pan_y - cam_before.pan_y) - 45.0) < 1e-3

    # Test Shift Ortho Lock (Horizontal & Vertical alignment during Pick 2 Points)
    win.canvas.start_pick_mode()
    p1_world = (100.0, 120.0)
    win.canvas._pick_pts = [p1_world]
    win.canvas._snapped_pt = None
    # Horizontal-dominant hover (dx=80, dy=14) with Shift held -> locks Y to 120.0
    win.canvas._hover_pt = (180.0, 134.0)
    win.canvas._ortho_lock = True
    h_pt, h_axis = win.canvas._resolve_active_pick_point()
    assert h_axis == "H"
    assert h_pt == (180.0, 120.0)
    # Vertical-dominant hover (dx=12, dy=95) with Shift held -> locks X to 100.0
    win.canvas._hover_pt = (112.0, 215.0)
    v_pt, v_axis = win.canvas._resolve_active_pick_point()
    assert v_axis == "V"
    assert v_pt == (100.0, 215.0)
    # Releasing Shift restores free cursor
    win.canvas._ortho_lock = False
    free_pt, free_axis = win.canvas._resolve_active_pick_point()
    assert free_axis is None
    assert free_pt == (112.0, 215.0)
    # Verify actual Shift+LeftClick emits pure horizontal distance (ignoring dy drift)
    emitted_dists = []
    win.canvas.two_points_picked.disconnect()
    win.canvas.two_points_picked.connect(lambda d: emitted_dists.append(d))
    win.canvas._pick_pts = [(100.0, 120.0)]
    # Test F3 toggles Osnap OFF for pure free-cursor Shift+Click test
    from PySide6.QtGui import QKeyEvent
    assert win.canvas._osnap_enabled is True
    win.canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F3, Qt.KeyboardModifier.NoModifier))
    assert win.canvas._osnap_enabled is False
    sx2, sy2 = win.canvas._world_to_screen(200.0, 135.0)
    ev_shift_click = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(sx2, sy2),
        QPointF(sx2, sy2),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ShiftModifier,
    )
    win.canvas.mousePressEvent(ev_shift_click)
    assert len(emitted_dists) == 1
    from app.models import PT_TO_MM
    assert abs(emitted_dists[0] - (100.0 * PT_TO_MM)) < 1e-3
    win.canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F3, Qt.KeyboardModifier.NoModifier))
    assert win.canvas._osnap_enabled is True
    win.canvas.two_points_picked.connect(win._on_two_points_picked)

    # Test Escape key cancels Pick 2 Points
    assert win.canvas.is_pick_active() is True
    win._on_escape_pressed()
    assert win.canvas.is_pick_active() is False

    # Zoom Tab 1, switch to Tab 2, switch back -> Tab 1 camera preserved!
    win.canvas.zoom_by(1.5)
    z_tab1 = win.canvas.get_camera_state().zoom
    tab2_id = win._pages[1].page_id
    tab1_id = win._pages[0].page_id

    win.open_page_tab(tab2_id)
    qapp.processEvents()
    assert win._active_page_id == tab2_id

    win.open_page_tab(tab1_id)
    qapp.processEvents()
    assert abs(win.canvas.get_camera_state().zoom - z_tab1) < 1e-4

    # Verify export destination folder controls
    out_dir = tmp_path / "custom_export"
    out_dir.mkdir()
    win.inspector.set_output_dir(str(out_dir))
    assert win.inspector.get_output_dir() == str(out_dir)
    assert win.inspector.get_export_options().output_dir == str(out_dir)

    # Default must be Light Mode + Author credit present
    assert win._dark_theme is False
    assert "Tu Thanh Nhan" in win.lbl_author.text()

    # Verify Ratio +/- stepper updates scale cleanly
    win.inspector._nudge_scale(1)
    assert win.inspector.spin_scale.value() > 100.0

    # Stress-test sidebar checkbox tick/untick (regression test for Qt itemChanged use-after-free crash)
    active_before = win._active_page_id
    other_pid = win._pages[1].page_id
    other_item = win.left_panel._items_by_id[other_pid]
    for i in range(20):
        want = Qt.CheckState.Unchecked if (i % 2 == 0) else Qt.CheckState.Checked
        other_item.setCheckState(0, want)
        # Simulate Qt's follow-up itemClicked on the same QTreeWidgetItem pointer
        win.left_panel._on_item_clicked(other_item, 0)
        qapp.processEvents()
        # Underlying QTreeWidgetItem must NEVER be destroyed during tick/untick
        assert win.left_panel._items_by_id[other_pid] is other_item
        assert win._active_page_id == active_before
    # Also test All / None buttons preserve tree items
    win.left_panel._set_all_selected(False)
    qapp.processEvents()
    assert win.left_panel.lbl_count.text().startswith("0 /")
    win.left_panel._set_all_selected(True)
    qapp.processEvents()
    assert win.left_panel._items_by_id[other_pid] is other_item

    # Verify instant zero-recalculation cache hit when switching tabs in Cleaned mode
    tab1_id = win._pages[0].page_id
    tab2_id = win._pages[1].page_id
    win.open_page_tab(tab1_id)
    win._set_view_mode("cleaned")
    deadline = _time.monotonic() + 4.0
    while win.canvas.is_preview_busy() and _time.monotonic() < deadline:
        qapp.processEvents()
        _time.sleep(0.02)
    assert not win.canvas.is_preview_busy()

    # Switch to Tab 2 (triggers clean for Tab 2)
    win.open_page_tab(tab2_id)
    win._set_view_mode("cleaned")
    deadline = _time.monotonic() + 4.0
    while win.canvas.is_preview_busy() and _time.monotonic() < deadline:
        qapp.processEvents()
        _time.sleep(0.02)
    assert not win.canvas.is_preview_busy()

    # Switch BACK to Tab 1 -> MUST be an instant RAM cache hit (ZERO recalculation!)
    win.open_page_tab(tab1_id)
    qapp.processEvents()
    assert win.canvas.is_preview_busy() is False
    assert len(win.canvas._cleaned_bytes_cache) >= 2

    # Verify resizable left sidebar splitter + bottom Select All / Unselect All labels
    assert win.main_splitter.count() == 2
    assert win.left_panel.minimumWidth() <= 220
    assert win.left_panel.maximumWidth() >= 500
    assert win.left_panel.btn_all.text() == "Select All"
    assert win.left_panel.btn_none.text() == "Unselect All"

    # Verify custom spacious tab close button & clean non-fullscreen layout
    from PySide6.QtWidgets import QTabBar
    assert win.tab_bar.tabButton(0, QTabBar.ButtonPosition.RightSide) is not None
    assert win.tab_bar.drawBase() is False
    win.resize(1080, 660)
    qapp.processEvents()
    assert win.inspector.scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert win.inspector.scroll.horizontalScrollBar().isVisible() is False
    # Verify bottom HUD controls (300 DPI combo, zoom stepper, Fit) share exact 30px height & center Y
    assert win.combo_dpi.height() == 30
    assert win.zoom_box.height() == 30
    assert win.btn_fit.height() == 30
    cy_dpi = win.combo_dpi.geometry().center().y()
    cy_zoom = win.zoom_box.geometry().center().y()
    cy_fit = win.btn_fit.geometry().center().y()
    assert abs(cy_dpi - cy_zoom) <= 1
    assert abs(cy_dpi - cy_fit) <= 1

    # Test EN <-> VI language toggle & Light <-> Dark Grey theme toggle
    win._toggle_lang()
    assert win._lang == "vi"
    assert win.left_panel.btn_all.text() == "Chọn tất cả"
    assert win.left_panel.btn_none.text() == "Bỏ chọn tất cả"
    win._set_theme(True)
    assert win._dark_theme is True
    win._set_theme(False)
    assert win._dark_theme is False

    # Close a tab cleanly via _close_tab_by_id
    win._close_tab_by_id(win._pages[2].page_id)
    assert win.tab_bar.count() == 2

    win.close()


def test_sidebar_complete_close_and_cache_eviction(qapp, tmp_path: Path) -> None:
    """Closing a page, PDF file, or all files from the sidebar must remove tabs/pages
    and purge all RAM caches & open PyMuPDF file handles cleanly."""
    import time as _time

    pdf1 = generate_construction_sample_pdf(str(tmp_path / "A-101_multi.pdf"))
    pdf2 = generate_construction_sample_pdf(str(tmp_path / "S-201_other.pdf"))

    win = MainWindow(initial_pdfs=[pdf1, pdf2])
    win.show()
    qapp.processEvents()

    assert len(win._pages) == 6
    assert win.left_panel.btn_close_all.isEnabled() is True

    # Populate original, cleaned, and Osnap caches for pdf1 pages 0 & 1
    p1_0 = win._pages[0].page_id
    p1_1 = win._pages[1].page_id
    p1_2 = win._pages[2].page_id
    for pid in (p1_0, p1_1):
        win.open_page_tab(pid)
        win._set_view_mode("cleaned")
        deadline = _time.monotonic() + 4.0
        while win.canvas.is_preview_busy() and _time.monotonic() < deadline:
            qapp.processEvents()
            _time.sleep(0.02)
        qapp.processEvents()

    assert any(k.startswith(f"{p1_0}|") for k in win.canvas._cleaned_bytes_cache)
    assert any(k.startswith(f"{p1_1}|") for k in win.canvas._cleaned_bytes_cache)
    assert pdf1 in win.canvas._open_docs

    # 1. Remove a single page (p1_0) from multi-page pdf1
    win._on_close_page_requested(p1_0)
    qapp.processEvents()
    assert p1_0 not in win._pages_by_id
    assert p1_0 not in win._open_tabs
    assert p1_0 not in win._tab_cameras
    assert not any(k.startswith(f"{p1_0}|") for k in win.canvas._orig_pixmap_cache)
    assert not any(k.startswith(f"{p1_0}|") for k in win.canvas._cleaned_pixmap_cache)
    assert not any(k.startswith(f"{p1_0}|") for k in win.canvas._cleaned_bytes_cache)
    assert not any(k.startswith(f"{p1_0}|") for k in win.canvas._displaylist_cache)
    assert p1_0 not in win.canvas._snap_bundle_cache
    # pdf1 still has p1_1 and p1_2 loaded, so its doc handle remains usable
    assert len(win._pages) == 5
    assert pdf1 in win.canvas._open_docs

    # 2. Completely close entire pdf1 from the sidebar (while p1_1 is active!)
    win._on_close_file_requested(pdf1)
    qapp.processEvents()
    for pid in (p1_0, p1_1, p1_2):
        assert pid not in win._pages_by_id
        assert pid not in win._open_tabs
        assert pid not in win._tab_cameras
        assert not any(k.startswith(f"{pid}|") for k in win.canvas._orig_pixmap_cache)
        assert not any(k.startswith(f"{pid}|") for k in win.canvas._cleaned_pixmap_cache)
        assert not any(k.startswith(f"{pid}|") for k in win.canvas._cleaned_bytes_cache)
        assert not any(k.startswith(f"{pid}|") for k in win.canvas._displaylist_cache)
        assert pid not in win.canvas._snap_bundle_cache
    # pdf1 handle MUST be closed & released so Windows doesn't lock the file
    assert pdf1 not in win.canvas._open_docs
    assert len(win._pages) == 3

    # Also verify single-column delegate file header row has full 20x20 close button rect
    first_top = win.left_panel.tree.topLevelItem(0)
    assert first_top is not None
    assert win.left_panel.tree.columnCount() == 1
    idx0 = win.left_panel.tree.indexFromItem(first_top, 0)
    rect0 = win.left_panel.tree.visualRect(idx0)
    close_rect0 = win.left_panel._delegate.close_button_rect(rect0)
    assert rect0.height() >= 30
    assert close_rect0.width() == 20
    assert close_rect0.height() == 20
    assert win.left_panel._hit_close_index(close_rect0.center()) == idx0

    # 3. Close All & Free Cache
    win._on_close_all_files()
    qapp.processEvents()
    assert len(win._pages) == 0
    assert len(win._pages_by_id) == 0
    assert len(win._open_tabs) == 0
    assert len(win._tab_cameras) == 0
    assert win._active_page_id is None
    assert win.tab_bar.count() == 0
    assert len(win.canvas._orig_pixmap_cache) == 0
    assert len(win.canvas._cleaned_pixmap_cache) == 0
    assert len(win.canvas._cleaned_bytes_cache) == 0
    assert len(win.canvas._cleaned_doc_cache) == 0
    assert len(win.canvas._thin_orig_bytes_cache) == 0
    assert len(win.canvas._thin_orig_doc_cache) == 0
    assert len(win.canvas._highlight_rects_cache) == 0
    assert len(win.canvas._displaylist_cache) == 0
    assert len(win.canvas._snap_bundle_cache) == 0
    assert len(win.canvas._open_docs) == 0
    assert win.left_panel.btn_close_all.isEnabled() is False

    win.close()

