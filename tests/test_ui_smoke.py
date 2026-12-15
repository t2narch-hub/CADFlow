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

    # Test EN <-> VI language toggle & Light <-> Dark Grey theme toggle
    win._toggle_lang()
    assert win._lang == "vi"
    win._set_theme(True)
    assert win._dark_theme is True
    win._set_theme(False)
    assert win._dark_theme is False

    # Close a tab cleanly
    win._on_tab_close_requested(2)
    assert win.tab_bar.count() == 2

    win.close()
