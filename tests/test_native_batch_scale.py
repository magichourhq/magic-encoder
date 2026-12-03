"""Native import/preview scale regression; optional durable observations via env."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

QtCore = pytest.importorskip("PySide6.QtCore")
QtTest = pytest.importorskip("PySide6.QtTest")
from PySide6.QtCore import QProcess, QTimer, Qt, qInstallMessageHandler
from PySide6.QtTest import QTest
from magic_encoder.ui import MainWindow, configure_application

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "magic_encoder" / "ui.py").is_file())
COLORS = {"red": (255, 0, 0), "lime": (0, 255, 0), "blue": (0, 0, 255), "yellow": (255, 255, 0)}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def resource_sample():
    pid = os.getpid()
    status = Path(f"/proc/{pid}/status").read_text()
    wanted = ("VmRSS:", "Threads:")
    result = {line.split(":")[0]: line.split(":", 1)[1].strip() for line in status.splitlines() if line.startswith(wanted)}
    result["fd_count"] = len(list(Path(f"/proc/{pid}/fd").iterdir()))
    children = []
    pending = [pid]
    while pending:
        parent = pending.pop()
        try:
            direct = Path(f"/proc/{parent}/task/{parent}/children").read_text().split()
        except FileNotFoundError:
            continue
        for child in direct:
            child = int(child)
            try:
                fields = Path(f"/proc/{child}/stat").read_text().split(")", 1)[1].split()
                command = Path(f"/proc/{child}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            except FileNotFoundError:
                continue
            children.append({"pid": child, "start_ticks": fields[19], "command": command})
            pending.append(child)
    result["children"] = children
    return result


def still_same_child(child):
    try:
        fields = Path(f"/proc/{child['pid']}/stat").read_text().split(")", 1)[1].split()
    except FileNotFoundError:
        return False
    return fields[19] == child["start_ticks"]


def image_center(label):
    image = label.pixmap().toImage()
    assert not image.isNull(), f"Expected a real decoded preview, got: {label.text()}"
    color = image.pixelColor(image.width() // 2, image.height() // 2)
    return (color.red(), color.green(), color.blue())


def assert_color(actual, expected):
    assert all(abs(a - b) <= 16 for a, b in zip(actual, expected)), (actual, expected)


def test_native_batch_import_and_preview_lifecycle():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Fixture creation needs system FFmpeg/ffprobe")
    app = configure_application()
    app.setQuitOnLastWindowClosed(False)
    evidence_env = os.environ.get("MAGIC_ENCODER_NATIVE_BATCH_EVIDENCE")
    evidence = Path(evidence_env).resolve() if evidence_env else None
    if evidence:
        evidence.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.TemporaryDirectory(prefix="magic-encoder-native-batch-")
    base = Path(temporary.name)
    source = base / "Source files"
    source.mkdir()
    switch_wait_ms = int(os.environ.get("MAGIC_ENCODER_PREVIEW_SWITCH_MS", "8"))
    assert 0 <= switch_wait_ms <= 30
    observations = {"rapid_switch_wait_ms": switch_wait_ms, "started_at": datetime.now(timezone.utc).isoformat(), "pid": os.getpid(),
                    "platform": os.environ.get("QT_QPA_PLATFORM"), "workspace": str(base),
                    "tested_ui_sha256": sha(ROOT / "magic_encoder/ui.py"), "tested_core_sha256": sha(ROOT / "magic_encoder/core.py"),
                    "recipe": [], "source_count": 32, "destination_count": 2, "expected_rows": 64,
                    "scope": "Actual Qt import worker and real FFmpeg source/proposed previews. No batch export.",
                    "qt_messages": [], "samples": [], "settled_previews": [], "rapid_switches": 0}
    window = None
    owned_children = {}
    old_handler = qInstallMessageHandler(lambda kind, context, text: observations["qt_messages"].append(str(text)))
    passed = False
    timer = None
    try:
        for color in COLORS:
            path = base / f"seed-{color}.mp4"
            command = [shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-y", "-filter_threads", "1", "-filter_complex_threads", "1",
                       "-f", "lavfi", "-i", f"color=c={color}:s=160x96:r=30:d=4", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
                       "-vf", "setsar=1", "-c:v", "libx264", "-preset", "ultrafast", "-threads", "2", "-pix_fmt", "yuv420p",
                       "-af", "volume=0.2", "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-movflags", "+faststart", str(path)]
            observations["recipe"].append(command)
            result = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
            assert result.returncode == 0 and not result.stderr, result.stderr.decode("utf-8", "replace")
        for index in range(32):
            color = list(COLORS)[index % len(COLORS)]
            destination = source / f"{index:02d}_{color}.mp4"
            shutil.copyfile(base / f"seed-{color}.mp4", destination)
            destination.with_suffix(".srt").write_text("1\n00:00:00,500 --> 00:00:01,500\nSynthetic color panel\n", encoding="utf-8")
        before = {str(p.relative_to(source)): {"sha256": sha(p), "mtime_ns": p.stat().st_mtime_ns} for p in sorted(source.iterdir())}
        window = MainWindow()
        failures = []
        window.error = lambda title, message: failures.append(f"{title}: {message}")
        window.show()
        app.processEvents()
        ticks = []
        phase = ["setup"]
        previous_tick = [time.monotonic()]
        last_resource = [0.0]
        def tick():
            now = time.monotonic()
            ticks.append({"phase": phase[0], "gap_ms": (now - previous_tick[0]) * 1000})
            previous_tick[0] = now
            if now - last_resource[0] >= .1:
                sample = resource_sample()
                sample["phase"] = phase[0]
                observations["samples"].append(sample)
                for child in sample["children"]:
                    owned_children[(child["pid"], child["start_ticks"])] = child
                last_resource[0] = now
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(tick)
        timer.start()
        def pump_until(predicate, timeout=120):
            deadline = time.monotonic() + timeout
            while not predicate() and time.monotonic() < deadline:
                app.processEvents()
                QTest.qWait(10)
            app.processEvents()
            assert predicate(), f"Native operation timed out; phase={phase[0]}, busy={window._busy}"
            assert not failures, failures
        observations["before_import"] = resource_sample()
        window.project_path.setText(str(base / "Delivery project"))
        window.source_path.setFocus()
        QTest.keyClicks(window.source_path, str(source))
        phase[0] = "import"
        previous_tick[0] = time.monotonic()
        started = time.monotonic()
        QTest.keyClick(window.source_path, Qt.Key.Key_Return)
        assert window._busy == "Inspecting source files"
        pump_until(lambda: not window._busy)
        observations["import_seconds"] = time.monotonic() - started
        assert window.table.rowCount() == 64
        assert len(window._jobs) == 64
        assert all(job["status"] == "pending" and not job["approved"] for job in window._jobs)
        assert not window.start_button.isEnabled()
        observations["actual_rows"] = window.table.rowCount()
        observations["after_import"] = resource_sample()
        phase[0] = "settled_preview_switches"
        sequence = [0, 3, 8, 15, 20, 27, 32, 39, 44, 51, 56, 63]
        def previews_done():
            processes = [window._preview_process, window._fix_preview_process]
            return all(p is not None and p.state() == QProcess.ProcessState.NotRunning for p in processes)
        def check_selected(row):
            selected = window._jobs[row]
            assert window.selected_job()["id"] == selected["id"]
            assert window.selection_title.text() == selected["source_name"]
            expected = COLORS[selected["source_name"].split("_", 1)[1].split(".")[0]]
            original, proposed = image_center(window.preview), image_center(window.fix_preview)
            assert_color(original, expected)
            assert_color(proposed, expected)
            observations["settled_previews"].append({"row": row, "source": selected["source_name"], "target": selected["target"],
                                                     "source_rgb": original, "proposed_rgb": proposed, "expected_rgb": expected})
        for row in sequence:
            window.table.selectRow(row)
            pump_until(previews_done, 20)
            check_selected(row)
        phase[0] = "rapid_preview_switches"
        for index in range(160):
            row = (index * 13 + 7) % 64
            window.table.selectRow(row)
            app.processEvents()
            QTest.qWait(switch_wait_ms)
            for child in resource_sample()["children"]:
                owned_children[(child["pid"], child["start_ticks"])] = child
            observations["maximum_retiring_previews_observed"] = max(observations.get("maximum_retiring_previews_observed", 0), len(window._retiring_preview_processes))
            observations["rapid_switches"] += 1
        final_row = 62
        window.table.selectRow(final_row)
        pump_until(previews_done, 20)
        # Flush queued error/finished callbacks after the last images are ready.
        QTest.qWait(200)
        app.processEvents()
        check_selected(final_row)
        if evidence:
            assert window.grab().save(str(evidence / "actual-64-row-native-window.png"))
        phase[0] = "close_with_active_previews"
        window.table.selectRow(5)
        for process in (window._preview_process, window._fix_preview_process):
            assert process is not None
            assert process.waitForStarted(1000), process.errorString()
        pids = [int(p.processId()) for p in (window._preview_process, window._fix_preview_process)]
        assert len(pids) == 2 and all(pids), pids
        observations["closing_preview_pids"] = pids
        for child in resource_sample()["children"]:
            owned_children[(child["pid"], child["start_ticks"])] = child
        window.close()
        QTest.qWait(200)
        app.processEvents()
        assert not window.isVisible()
        observations["after_close"] = resource_sample()
        remaining = [child for child in owned_children.values() if still_same_child(child)]
        observations["remaining_owned_children"] = remaining
        assert not remaining, remaining
        assert not window._retiring_preview_processes
        assert not observations["after_close"]["children"]
        after = {str(p.relative_to(source)): {"sha256": sha(p), "mtime_ns": p.stat().st_mtime_ns} for p in sorted(source.iterdir())}
        assert after == before
        observations["source_files_and_captions_unchanged"] = True
        observations["ticks"] = ticks
        observations["timer_by_phase"] = {name: {"count": len(gaps), "max_gap_ms": max(gaps), "p95_gap_ms": sorted(gaps)[int((len(gaps) - 1) * .95)]}
                                            for name in dict.fromkeys(t["phase"] for t in ticks)
                                            if (gaps := [t["gap_ms"] for t in ticks if t["phase"] == name])}
        # A user can still interact during source inspection; this threshold is
        # deliberately generous for a shared busy host and catches event-thread
        # inspection regressions measured in seconds per file.
        assert observations["timer_by_phase"]["import"]["count"] >= 20
        assert observations["timer_by_phase"]["import"]["max_gap_ms"] < 2000
        assert observations["after_close"]["fd_count"] <= observations["before_import"]["fd_count"] + 8
        bad_qt_messages = [message for message in observations["qt_messages"] if "Destroyed while process" in message or "QThread: Destroyed" in message]
        assert not bad_qt_messages, bad_qt_messages
        passed = True
    finally:
        if timer:
            timer.stop()
        if window:
            if window._busy:
                deadline = time.monotonic() + 120
                while window._busy and time.monotonic() < deadline:
                    app.processEvents()
                    QTest.qWait(20)
            window.close()
            app.processEvents()
        qInstallMessageHandler(old_handler)
        observations["finished_at"] = datetime.now(timezone.utc).isoformat()
        observations["passed"] = passed
        observations["owned_child_count_observed"] = len(owned_children)
        observations["workspace_retained"] = not passed
        if not passed:
            # Detach TemporaryDirectory cleanup, retaining the first failing
            # media/project and recipe for an exact local reproduction.
            temporary._finalizer.detach()
        else:
            assert not [child for child in owned_children.values() if still_same_child(child)]
            temporary.cleanup()
        if evidence:
            (evidence / "receipt.json").write_text(json.dumps(observations, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if not passed:
            print(f"Retained failing native workspace: {base}")
