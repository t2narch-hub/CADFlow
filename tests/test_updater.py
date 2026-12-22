"""Unit and integration tests for CADFlow's in-app online Auto-Updater."""

from __future__ import annotations

import hashlib
import http.server
import json
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path

from PySide6.QtWidgets import QApplication

from app.core.updater import (
    AppUpdateController,
    ReleaseInfo,
    _clean_relaunch_env,
    build_windows_updater_ps1,
    build_windows_updater_script,
    can_overwrite_exe,
    cleanup_old_update_artifacts,
    compute_file_sha256,
    default_update_staging_dir,
    is_update_available,
    launch_windows_self_update,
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
    assert can_overwrite_exe(fake_exe) is True
    for name in (
        "CADFlow.exe.bak",
        "CADFlow.exe.old",
        "CADFlow_update.exe.part",
        "CADFlow_update.exe",
    ):
        (tmp_path / name).write_bytes(b"old")
    cleanup_old_update_artifacts(fake_exe)
    assert fake_exe.exists()
    assert not (tmp_path / "CADFlow.exe.bak").exists()
    assert not (tmp_path / "CADFlow.exe.old").exists()
    assert not (tmp_path / "CADFlow_update.exe.part").exists()
    assert not (tmp_path / "CADFlow_update.exe").exists()

    script = build_windows_updater_script(
        Path(r"C:\Apps\CADFlow.exe"), Path(r"C:\Apps\CADFlow_update.exe"), pid=2222
    )
    assert 'set "PID=2222"' in script
    assert "timeout /t" not in script
    assert "ping -n 2 127.0.0.1" in script
    assert 'move /y "%BAK%" "%CUR%"' in script
    assert 'start "" "%CUR%"' in script

    ps1 = build_windows_updater_ps1(
        Path(r"C:\Users\Nhân\OneDrive - Arch (Private) Limited\Desktop\CADFlow.exe"),
        Path(r"C:\Temp\CADFlowUpdate\CADFlow_update.exe"),
        pid=2222,
        parent_pid=2200,
    )
    assert "$ChildPid = 2222" in ps1
    assert "$ParentPid = 2200" in ps1
    assert "OneDrive - Arch (Private) Limited" in ps1
    assert "Start-Sleep -Milliseconds 500" in ps1
    assert "Start-Process -FilePath $Cur" in ps1

    dirty_env = {
        "PATH": r"C:\Temp\_MEI99999;C:\Windows\System32",
        "_MEIPASS2": r"C:\Temp\_MEI99999",
        "_PYI_APPLICATION_HOME_DIR": r"C:\Temp\_MEI99999",
        "QT_PLUGIN_PATH": r"C:\Temp\_MEI99999\PySide6\plugins",
        "USERNAME": "architect",
    }
    clean = _clean_relaunch_env(dirty_env)
    assert "_MEIPASS2" not in clean
    assert "_PYI_APPLICATION_HOME_DIR" not in clean
    assert "QT_PLUGIN_PATH" not in clean
    assert "_MEI99999" not in clean["PATH"]
    assert "System32" in clean["PATH"]
    assert default_update_staging_dir().name == "CADFlowUpdate"


def test_windows_live_self_replace_waits_for_pid_and_overwrites(tmp_path: Path) -> None:
    """On Windows CI, run the real detached PowerShell self-updater on a OneDrive-style path."""
    if sys.platform != "win32":
        return

    desktop_dir = tmp_path / "OneDrive - Công ty (Private) Limited" / "Desktop"
    staging_dir = tmp_path / "Staging"
    desktop_dir.mkdir(parents=True)
    staging_dir.mkdir(parents=True)

    cur_exe = desktop_dir / "CADFlow.exe"
    new_exe = staging_dir / "CADFlow_update.exe"
    old_bytes = b"OLD_CADFLOW_" + (b"A" * 4096)
    new_bytes = b"NEW_CADFLOW_" + (b"B" * 8192)
    cur_exe.write_bytes(old_bytes)
    new_exe.write_bytes(new_bytes)

    holder_code = "import sys, time; fh = open(sys.argv[1], 'r+b'); time.sleep(1.5); fh.close()"
    holder = subprocess.Popen([sys.executable, "-c", holder_code, str(cur_exe)])
    try:
        script_path = launch_windows_self_update(
            current_exe=cur_exe,
            new_exe=new_exe,
            pid=holder.pid,
            parent_pid=0,
            relaunch=False,
        )
        assert script_path.exists()

        deadline = time.monotonic() + 25.0
        replaced = False
        while time.monotonic() < deadline:
            try:
                if cur_exe.exists() and cur_exe.read_bytes() == new_bytes and not new_exe.exists():
                    replaced = True
                    break
            except OSError:
                pass
            time.sleep(0.25)

        assert replaced, "Expected CADFlow.exe to be overwritten and staged file deleted"
        assert [p.name for p in desktop_dir.iterdir()] == ["CADFlow.exe"]
    finally:
        if holder.poll() is None:
            holder.kill()
        holder.wait(timeout=5)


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
