"""Unit and integration tests for CADFlow's in-app online Auto-Updater."""

from __future__ import annotations

import hashlib
import http.server
import json
import socketserver
import threading
import time
from pathlib import Path

from PySide6.QtWidgets import QApplication

from app.core.updater import (
    AppUpdateController,
    ReleaseInfo,
    build_windows_updater_script,
    cleanup_old_update_artifacts,
    compute_file_sha256,
    is_update_available,
    parse_release_manifest,
    parse_version_tuple,
)
from app.ui.update_dialog import UpdateDialog


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _pump_events_until(predicate, timeout_sec: float = 5.0) -> bool:
    app = _get_app()
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


def test_version_and_sha_comparison() -> None:
    assert parse_version_tuple("1.5.0") > parse_version_tuple("1.4.0")
    newer = ReleaseInfo(
        version="1.5.0",
        commit_sha="abcdef1",
        build_time="2026-12-22T10:00:00Z",
        download_url="https://example.com/CADFlow.exe",
    )
    assert is_update_available("1.4.0", "1111111", "2026-12-21T10:00:00Z", newer) is True
    assert is_update_available("1.6.0", "1111111", "2026-12-21T10:00:00Z", newer) is False

    same_ver_newer = ReleaseInfo(
        version="1.4.0",
        commit_sha="beef222",
        build_time="2026-12-22T12:00:00Z",
        download_url="https://example.com/CADFlow.exe",
    )
    assert is_update_available("1.4.0", "cafe111", "2026-12-21T12:00:00Z", same_ver_newer) is True
    assert is_update_available("1.4.0", "beef222", "2026-12-22T12:00:00Z", same_ver_newer) is False
    assert is_update_available("1.4.0", "dev", "", same_ver_newer) is False


def test_manifest_cleanup_and_windows_script(tmp_path: Path) -> None:
    info = parse_release_manifest(
        {
            "version": "v1.4.0",
            "commit_sha": "AABBCC11",
            "build_time": "2026-12-21T14:00:00Z",
            "download_url": "https://example.com/CADFlow.exe",
            "sha256": "DEADBEEF",
            "size_bytes": 140_000_000,
            "notes": "- Auto-updater added",
        }
    )
    assert info.version == "1.4.0"
    assert info.display_label == "v1.4.0 (aabbcc1)"

    fake_exe = tmp_path / "CADFlow.exe"
    fake_exe.write_bytes(b"exe")
    for name in ("CADFlow.exe.bak", "CADFlow_update.exe.part", "CADFlow_update.exe"):
        (tmp_path / name).write_bytes(b"old")
    cleanup_old_update_artifacts(fake_exe)
    assert fake_exe.exists()
    assert not (tmp_path / "CADFlow.exe.bak").exists()
    assert not (tmp_path / "CADFlow_update.exe.part").exists()
    assert not (tmp_path / "CADFlow_update.exe").exists()

    script = build_windows_updater_script(
        Path(r"C:\Apps\CADFlow.exe"), Path(r"C:\Apps\CADFlow_update.exe"), pid=2222
    )
    assert 'set "PID=2222"' in script
    assert 'move /y "%BAK%" "%CUR%"' in script
    assert 'start "" "%CUR%"' in script


def test_updater_http_download_and_sha256_verification(tmp_path: Path) -> None:
    _get_app()

    payload = b"MZ" + (b"CADFlowBinaryPayload" * 4096)
    good_sha = hashlib.sha256(payload).hexdigest()
    serve_dir = tmp_path / "server"
    serve_dir.mkdir()
    (serve_dir / "CADFlow.exe").write_bytes(payload)

    class _QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(serve_dir), **kwargs)

        def log_message(self, format, *args):
            pass

    httpd = socketserver.TCPServer(("127.0.0.1", 0), _QuietHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    try:
        manifest = {
            "version": "9.9.9",
            "commit_sha": "abc1234",
            "build_time": "2027-01-01T00:00:00Z",
            "sha256": good_sha,
            "size_bytes": len(payload),
            "download_url": f"http://127.0.0.1:{port}/CADFlow.exe",
            "notes": "- Test update",
        }
        (serve_dir / "version.json").write_text(json.dumps(manifest), encoding="utf-8")

        ctrl = AppUpdateController(manifest_url=f"http://127.0.0.1:{port}/version.json")
        found: list[ReleaseInfo] = []
        ctrl.update_available.connect(lambda info: found.append(info))
        ctrl.check_async(manual=True)
        assert _pump_events_until(lambda: len(found) == 1)

        ready: list[str] = []
        ctrl.download_ready.connect(lambda p, _i: ready.append(p))
        ctrl.download_update_async(found[0], dest_dir=tmp_path / "ok")
        assert _pump_events_until(lambda: len(ready) == 1)
        assert compute_file_sha256(Path(ready[0])) == good_sha

        bad_info = ReleaseInfo(
            version="9.9.9",
            commit_sha="abc1234",
            build_time="2027-01-01T00:00:00Z",
            download_url=f"http://127.0.0.1:{port}/CADFlow.exe",
            sha256="0" * 64,
            size_bytes=len(payload),
        )
        errs: list[str] = []
        ctrl.download_failed.connect(lambda msg: errs.append(msg))
        ctrl.download_update_async(bad_info, dest_dir=tmp_path / "bad")
        assert _pump_events_until(lambda: len(errs) == 1)
        assert "checksum mismatch" in errs[0].lower()
        ctrl.shutdown()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_update_dialog_light_dark_smoke() -> None:
    _get_app()
    rel = ReleaseInfo(
        version="1.5.0",
        commit_sha="f00ba12",
        build_time="2026-12-22T09:00:00Z",
        download_url="https://example.com/CADFlow.exe",
        size_bytes=142_000_000,
        notes="- In-app Auto-Updater",
    )
    ctrl = AppUpdateController()
    for lang in ("en", "vi"):
        for dark in (False, True):
            dlg = UpdateDialog(rel, ctrl, lang=lang, dark_mode=dark)
            assert "&&" in dlg.btn_install.text()
            dlg.done(0)
    ctrl.shutdown()
