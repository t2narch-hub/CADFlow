"""Offscreen PySide6 UI smoke tests covering multi-tab workspace, preview modes, and i18n."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from app.ui.main_window import MainWindow
from tests.generate_sample_pdfs import generate_construction_sample_pdf


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_main_window_multitab_and_preview_modes(qapp, tmp_path: Path) -> None:
    pdf_path = generate_construction_sample_pdf(str(tmp_path / "A-101_ui_test.pdf"))
    win = MainWindow(initial_pdfs=[pdf_path])
    win.show()
    qapp.processEvents()

    # All 3 pages loaded and opened as tabs
    assert len(win._pages) == 3
    assert win.tab_bar.count() == 3

    # Test switching view modes (Original / Highlight / Cleaned)
    win._set_view_mode("original")
    win._set_view_mode("highlight")
    win._set_view_mode("cleaned")
    qapp.processEvents()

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

    # Test EN <-> VI language toggle & Dark <-> Light theme toggle
    win._toggle_lang()
    assert win._lang == "vi"
    win._toggle_theme()
    assert win._dark_theme is False

    # Close a tab cleanly
    win._on_tab_close_requested(2)
    assert win.tab_bar.count() == 2

    win.close()
