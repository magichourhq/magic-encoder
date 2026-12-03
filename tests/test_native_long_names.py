"""Keep real long selected source names inside the native inspection viewport."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import QProcess, Qt, qInstallMessageHandler
from PySide6.QtTest import QTest
from shiboken6 import isValid

from magic_encoder.core import Preset
from magic_encoder.ui import MainWindow, configure_application


def test_actual_long_names_keep_inspection_and_actions_reachable(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Real local FFmpeg and ffprobe are required")
    app = configure_application()
    app.setQuitOnLastWindowClosed(False)
    source = tmp_path / "Source files"
    source.mkdir()
    names = ["01_short.mp4", "02_" + "campaign_" * 26 + "xxx.mp4", "03_" + "🎬" * 61 + ".mp4"]
    result = subprocess.run([
        shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-filter_threads", "1",
        "-f", "lavfi", "-i", "color=c=blue:s=180x320:r=30:d=2",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
        "-threads", "2", "-pix_fmt", "yuv420p", "-af", "volume=0.2", "-c:a", "aac",
        "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(source / names[0])],
        capture_output=True, timeout=90)
    assert result.returncode == 0 and not result.stderr, result.stderr
    for name in names[1:]:
        shutil.copyfile(source / names[0], source / name)
    for name in names:
        (source / name).with_suffix(".srt").write_text("1\n00:00:00,250 --> 00:00:01,500\nAuthored blue panel\n", encoding="utf-8")
    originals = {path: (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
                 for path in source.iterdir()}
    messages = []
    old_handler = qInstallMessageHandler(lambda kind, context, message: messages.append(message))
    window = MainWindow()
    failures = []
    preview_processes = []
    window.error = lambda title, message: failures.append(f"{title}: {message}")
    window.presets[0] = Preset(id="long-name-test", name="Native delivery", width=180, height=320,
                               fps=30, duration_seconds=2, min_duration=1, max_duration=3)
    window._refresh_presets()
    window.preset_checks[1].setChecked(False)
    window.resize(1060, 700)
    window.show()

    def pump(predicate, timeout=60):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            app.processEvents()
            QTest.qWait(20)
        app.processEvents()
        assert predicate(), "Native operation timed out"
        assert not failures, failures

    try:
        window.project_path.setText(str(tmp_path / "Delivery project"))
        window.source_path.setText(str(source))
        QTest.keyClick(window.source_path, Qt.Key.Key_Return)
        pump(lambda: not window._busy)
        assert len(window._jobs) == len(names)
        assert all(not [issue for issue in job["plan"]["issues"] if issue["severity"] == "blocker"]
                   for job in window._jobs)
        # Select the long ASCII row first so the unchanged implementation
        # exposes its inaccessible content width before metadata assertions.
        for row in (1, 2, 0):
            name = names[row]
            window.table.selectRow(row)
            window.show_selected()
            pump(lambda: all(process is None or process.state() == QProcess.ProcessState.NotRunning
                             for process in (window._preview_process, window._fix_preview_process)))
            preview_processes.extend(process for process in (window._preview_process, window._fix_preview_process)
                                     if process is not None)
            viewport = window.inspection_scroll.viewport()
            content = window.inspection_scroll.widget()
            assert window.width() == 1060 and window.height() == 700
            assert content.width() <= viewport.width(), (name, content.width(), viewport.width())
            assert window.selection_title.text() == name
            assert window.selection_title.accessibleName() == name
            assert window.selection_title.toolTip() == str(source / name)
            assert window.table.item(row, 0).toolTip() == str(source / name)
            for widget in (window.selection_title, window.facts, window.plan, window.preview, window.fix_preview):
                position = widget.mapTo(content, widget.rect().topLeft())
                assert position.x() >= 0 and position.x() + widget.width() <= content.width(), name
                window.inspection_scroll.ensureWidgetVisible(widget, 0, 0)
                app.processEvents()
                assert widget.visibleRegion().boundingRect().width() == widget.width(), name
                assert widget.visibleRegion().boundingRect().height() > 0, name
            for label in (window.preview, window.fix_preview):
                assert not label.pixmap().isNull(), label.text()
            for button in (window.approve_button, window.cancel_button, window.retry_button,
                           window.pause_button, window.start_button, window.edit_selected_button,
                           window.reinspect_button):
                assert button.visibleRegion().contains(button.rect()), button.text()
            window.tabs.setCurrentIndex(1)
            for button in (window.apply_choices_button, window.approve_selected_button):
                window.choices_scroll.ensureWidgetVisible(button, 0, 6)
                app.processEvents()
                assert button.visibleRegion().contains(button.rect()), button.text()
            window.tabs.setCurrentIndex(0)
        assert originals == {path: (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
                             for path in source.iterdir()}
    finally:
        if window._busy and window.session:
            window.session.stop_after_current()
            pump(lambda: not window._busy)
        window.close()
        app.processEvents()
        stopped = all(not isValid(process) or process.state() == QProcess.ProcessState.NotRunning
                      for process in preview_processes)
        qInstallMessageHandler(old_handler)
        assert not window.isVisible()
        assert not window._retiring_preview_processes
        assert stopped
        assert not [message for message in messages if "QProcess" in message], messages
