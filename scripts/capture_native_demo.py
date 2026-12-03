#!/usr/bin/env python3
"""Record a continuous journey through the real native GUI on a private Xvfb.

This is a reproducible product demonstration, not a slideshow or UI simulation.
All media is the rights-cleared fixture campaign already in this repository.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def file_identity(path):
    info = Path(path).stat()
    return {"sha256": digest(path), "size": info.st_size, "mode": info.st_mode,
            "mtime_ns": info.st_mtime_ns}


def process_identity(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return {"pid": pid, "start_ticks": fields[19], "state": fields[0]}


def preset_menu(app, window, index, action_name, modal, capture, note):
    """Click a real split menu and its real modal controls."""
    from PySide6.QtCore import QPoint, QTimer, Qt
    from PySide6.QtTest import QTest
    button = window.preset_edits[index]
    action = next(value for value in button.menu().actions()
                  if value.objectName() == action_name + str(index))
    errors = []

    def guarded(call):
        def run():
            try:
                call()
            except BaseException as exc:
                errors.append(str(exc))
                active = app.activeModalWidget()
                if active is not None:
                    active.reject()
                button.menu().close()
        return run

    def choose():
        assert button.menu().isVisible(), "The actual preset menu did not open"
        capture("menu-" + action_name)
        QTest.qWait(900)
        QTimer.singleShot(200, guarded(modal))
        QTest.mouseClick(button.menu(), Qt.MouseButton.LeftButton,
                         pos=button.menu().actionGeometry(action).center())

    QTimer.singleShot(200, guarded(choose))
    QTest.mouseClick(button, Qt.MouseButton.LeftButton,
                     pos=QPoint(button.width() - 7, button.height() // 2))
    app.processEvents()
    if errors:
        raise RuntimeError("; ".join(errors))
    note("Clicked actual preset card menu: " + action_name)


def save_preset_journey(args):
    sys.path.insert(0, str(ROOT))
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialogButtonBox, QInputDialog, QLineEdit
    from magic_encoder.presets import PresetLibrary
    from magic_encoder.ui import MainWindow, PresetEditor, configure_application
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
    app = configure_application()
    app.setQuitOnLastWindowClosed(False)
    window = MainWindow()
    window.show()
    origin = float(os.environ.get("MAGIC_ENCODER_DEMO_START_MONOTONIC", time.monotonic()))
    frames = args.output.parent / (args.output.stem + "-preset-frames")
    frames.mkdir(parents=True, exist_ok=False)
    events, failures = [], []
    result = {"process": process_identity(os.getpid()), "mode": "actual native preset save"}

    def note(action):
        events.append({"elapsed_seconds": round(time.monotonic() - origin, 3), "action": action})

    def capture(name):
        app.processEvents()
        QTest.qWait(80)
        assert window.screen().grabWindow(0).save(str(frames / (name + ".png")))
        note("Captured actual native state: " + name)

    def click(widget):
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        app.processEvents()

    def run():
        try:
            capture("00-first-process")
            QTest.qWait(1000)
            expected = window.presets[0].to_dict()
            editor_errors = []
            def inspect_editor():
                try:
                    modal = app.activeModalWidget()
                    assert isinstance(modal, PresetEditor)
                    assert (modal.width.value(), modal.height.value()) == (1080, 1920)
                    assert float(modal.fps.text()) == 30 and modal.duration.value() == 4
                    assert modal.bitrate.value() == 192 and modal.sample_rate.currentData() == 48000
                    assert modal.channels.currentData() == 2 and modal.captions.isChecked()
                    capture("01-full-preset-top")
                    QTest.qWait(1200)
                    scrollbar = modal.scroll.verticalScrollBar()
                    scrollbar.setFocus()
                    QTest.keyClick(scrollbar, Qt.Key.Key_End)
                    app.processEvents()
                    assert scrollbar.value() == scrollbar.maximum()
                    capture("02-full-preset-caption-rule")
                    QTest.qWait(1200)
                    click(modal.buttons.button(QDialogButtonBox.StandardButton.Save))
                    note("Reviewed geometry, rate, duration, AAC and caption requirements in the real editor")
                except BaseException as exc:
                    editor_errors.append(str(exc))
                    if app.activeModalWidget() is not None:
                        app.activeModalWidget().reject()
            QTimer.singleShot(200, inspect_editor)
            click(window.preset_edits[0])
            assert not editor_errors, editor_errors
            assert window.presets[0].to_dict() == expected

            def fill_name():
                modal = app.activeModalWidget()
                assert isinstance(modal, QInputDialog)
                edit = modal.findChild(QLineEdit)
                edit.setFocus()
                QTest.keyClick(edit, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
                QTest.keyClicks(edit, "Campaign Reels 30")
                capture("03-save-name")
                QTest.qWait(1200)
                click(modal.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok))
            preset_menu(app, window, 0, "savePreset", fill_name, capture, note)
            saved = window.presets[0]
            assert saved.id != expected["id"] and saved.name == "Campaign Reels 30"
            assert {k:v for k,v in saved.to_dict().items() if k not in {"id", "name"}} == {
                k:v for k,v in expected.items() if k not in {"id", "name"}}
            library = PresetLibrary()
            assert library.get(saved.id) == saved
            preset_file = library.directory / (saved.id + ".magic-preset.json")
            result.update(saved_preset=saved.to_dict(), saved_file=str(preset_file),
                          saved_file_identity=file_identity(preset_file))
            capture("04-saved-card")
            note("Saved the complete named contract through the real menu; closing first GUI process")
            QTest.qWait(1500)
        except BaseException as exc:
            failures.append(str(exc))
            capture("failure")
        finally:
            modal = app.activeModalWidget()
            if modal is not None:
                modal.reject()
            window.close()
            app.processEvents()
            app.quit()
    window.error = lambda title, message: failures.append(title + ": " + str(message))
    QTimer.singleShot(300, run)
    app.exec()
    result.update(events=events, failures=failures, finished_at=dt.datetime.now(dt.timezone.utc).isoformat())
    args.output.with_suffix(".preset-save.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"mode": "save", "pid": os.getpid(), "failures": failures}))
    return int(bool(failures))


def journey(args):
    from PySide6.QtCore import QPoint, QRect, QTimer, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialogButtonBox, QFileDialog, QLineEdit

    sys.path.insert(0, str(ROOT))
    from magic_encoder.ui import MainWindow, SavedPresetChooser, configure_application

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
    app = configure_application()
    window = MainWindow()
    window.show()
    events = []
    failures = []
    started = time.monotonic()
    origin = float(os.environ.get("MAGIC_ENCODER_DEMO_START_MONOTONIC", started))
    state = {"step": -2 if args.preset_reuse else 0, "wait_since": started}
    layout_receipt = {}
    screenshot_dir = args.output.parent / (args.output.stem + "-frames")
    screenshot_dir.mkdir(parents=True, exist_ok=False)

    def note(action):
        events.append({"elapsed_seconds": round(time.monotonic() - origin, 3), "action": action})

    def capture(name):
        path = screenshot_dir / (name + ".png")
        app.processEvents()
        QTest.qWait(80)
        window.screen().grabWindow(0).save(str(path))
        note("Captured actual native state: " + name)

    def fail(message):
        failures.append(message)
        note("Failure: " + message)
        capture("failure")
        if not window._busy:
            timer.stop()
            window.close()
            app.quit()

    def intercept_error(title, message):
        fail(title + ": " + message)

    window.error = intercept_error

    def click(button):
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def tab(index):
        bar = window.tabs.tabBar()
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(index).center())

    def select_job(source_name, target=None):
        target = target or window.presets[0].id
        row = next(i for i, j in enumerate(window._jobs) if j["source_name"] == source_name and j["target"] == target)
        item = window.table.item(row, 0)
        window.table.scrollToItem(item)
        QTest.mouseClick(window.table.viewport(), Qt.MouseButton.LeftButton, pos=window.table.visualItemRect(item).center())

    def fill_file_dialog():
        dialog = app.activeModalWidget()
        if not isinstance(dialog, QFileDialog):
            fail("The real local adjustments picker did not open")
            return
        edit = dialog.findChild(QLineEdit, "fileNameEdit")
        if edit is None:
            fail("Could not locate the native file-name input")
            dialog.reject()
            return
        expected = str(ROOT / "fixtures" / "approved-adjustments.json")
        edit.setFocus()
        QTest.keyClick(edit, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(edit, expected, delay=5)
        QTest.qWait(350)
        if edit.text() != expected:
            capture("failure-reviewed-picker-text")
            dialog.reject()
            fail("Native reviewed-adjustments picker did not retain the complete absolute path")
            return
        capture("03-reviewed-adjustment-picker")
        buttons = dialog.findChild(QDialogButtonBox)
        click(buttons.button(QDialogButtonBox.StandardButton.Open))
        note("Selected the existing reviewed fixture adjustments in the real file picker")
        def ensure_picker_closed():
            modal = app.activeModalWidget()
            if isinstance(modal, QFileDialog):
                capture("failure-reviewed-picker-still-open")
                modal.reject()
                fail("The native reviewed-adjustments picker did not accept the verified absolute file path")
        QTimer.singleShot(1500, ensure_picker_closed)

    def advance():
        if failures:
            if not window._busy:
                timer.stop()
                window.close()
                app.quit()
            return
        if time.monotonic() - started > 360:
            fail("Native journey exceeded six minutes")
            return
        step = state["step"]
        if window._busy:
            if step == 6 and not state.get("progress_captured") and any(j.get("status") == "running" for j in window._jobs):
                capture("05-real-export-progress")
                state["progress_captured"] = True
            return
        if step == -2:
            state["step"] = -1
            saved = json.loads(args.output.with_suffix(".preset-save.json").read_text())["saved_preset"]
            def choose_saved():
                modal = app.activeModalWidget()
                assert isinstance(modal, SavedPresetChooser)
                item = next(modal.entries.item(i) for i in range(modal.entries.count())
                            if modal.entries.item(i).text() == "Campaign Reels 30")
                QTest.mouseClick(modal.entries.viewport(), Qt.MouseButton.LeftButton,
                    pos=modal.entries.visualItemRect(item).center())
                capture("00-fresh-process-saved-chooser")
                QTest.qWait(1500)
                click(modal.buttons.button(QDialogButtonBox.StandardButton.Open))
            try:
                preset_menu(app, window, 0, "useSavedPreset", choose_saved, capture, note)
                assert window.presets[0].to_dict() == saved
                assert window.presets[1].id == "linkedin"
                state["loaded_preset"] = saved
                capture("00-fresh-process-restored-contract")
                note("Fresh GUI process loaded all seventeen saved fields through the actual chooser")
                state["step"] = 0
            except BaseException as exc:
                fail(str(exc))
        elif step == 0:
            capture("00-empty")
            window.project_path.setFocus()
            QTest.keyClicks(window.project_path, str(args.project))
            window.source_path.setFocus()
            QTest.keyClicks(window.source_path, str(ROOT / "fixtures" / "campaign"))
            note("Entered source and destination in native controls; pressed Enter to import")
            state["step"] = 1
            QTest.keyClick(window.source_path, Qt.Key.Key_Return)
        elif step == 1:
            if len(window._jobs) != 12:
                fail("Expected the six-source, two-destination queue")
                return
            capture("01-imported-preflight")
            if args.inspect_only:
                available = window.screen().availableGeometry()
                def rect(value):
                    return {"x": value.x(), "y": value.y(), "width": value.width(), "height": value.height()}
                controls = {"source": window.source_path, "import": window.import_button,
                            "preset_reels": window.preset_edits[0], "preset_linkedin": window.preset_edits[1],
                            "destination": window.project_path, "choose_destination": window.destination_button,
                            "start_queue": window.start_button, "approve_fixes": window.approve_button,
                            "reviewed_adjustments": window.adjustment_button}
                layout_receipt.update(screen=rect(available), window=rect(window.frameGeometry()), controls={})
                for name, widget in controls.items():
                    bounds = QRect(widget.mapToGlobal(QPoint()), widget.size())
                    layout_receipt["controls"][name] = {"bounds": rect(bounds), "visible": widget.isVisible(),
                                                        "inside_screen": available.contains(bounds),
                                                        "fully_visible_in_parent": widget.visibleRegion().contains(widget.rect())}
                note("Inspected the actual imported queue and control bounds at the requested native screen size")
                QTimer.singleShot(1500, lambda: capture("02-preview-ready"))
                def lower_actions():
                    scrollbar = window.sidebar_scroll.verticalScrollBar()
                    scrollbar.setFocus()
                    QTest.keyClick(scrollbar, Qt.Key.Key_End)
                    app.processEvents()
                    capture("03-sidebar-lower-actions")
                    layout_receipt["sidebar_scroll"] = {"maximum": scrollbar.maximum(), "value": scrollbar.value(),
                        "reviewed_adjustments_fully_visible": window.adjustment_button.visibleRegion().contains(window.adjustment_button.rect()),
                        "about_fully_visible": window.about_button.visibleRegion().contains(window.about_button.rect())}
                    note("Used the native sidebar scrollbar End key to reach the lower review and license actions")
                QTimer.singleShot(2500, lower_actions)
                state["step"] = 9
                state["wait_since"] = time.monotonic()
                return
            select_job("03_incorrect_rotation.mp4")
            state["step"] = 2
            state["wait_since"] = time.monotonic()
        elif step == 2:
            if time.monotonic() - state["wait_since"] < 1.5:
                return
            capture("02-rotation-before-review")
            tab(1)
            window.rotation.setFocus()
            QTest.keyClick(window.rotation, Qt.Key.Key_Down)
            note("Selected the explicit zero-degree orientation after reviewing the incorrectly rotated source")
            state["step"] = 3
            click(window.apply_choices_button)
        elif step == 3:
            tab(0)
            state["step"] = 4
            state["wait_since"] = time.monotonic()
        elif step == 4:
            if time.monotonic() - state["wait_since"] < 1.5:
                return
            if window.preview.pixmap().isNull() or window.fix_preview.pixmap().isNull():
                fail("Actual source and shared-filter proposed previews did not render")
                return
            capture("03-confirmed-upright-proposal")
            note("Loaded explicit caption panel timing references, clipping acceptance and caption offset choices")
            state["step"] = 5
            QTimer.singleShot(300, fill_file_dialog)
            click(window.adjustment_button)
        elif step == 5:
            if any(not j["plan"]["ready"] for j in window._jobs):
                fail("Reviewed fixture choices did not resolve all manual blockers")
                return
            select_job("05_caption_drift.mp4")
            tab(1)
            assert window.caption_offset.value() == -600
            capture("04-reviewed-caption-offset")
            note("Actual reviewed caption offset is minus600ms, with trusted authored panel anchors")
            state["step"] = 50
            state["wait_since"] = time.monotonic()
        elif step == 50:
            if time.monotonic() - state["wait_since"] < 1.5:
                return
            select_job("04_clipped_audio.mp4")
            assert window.accept_clipped.isChecked()
            capture("04-explicit-clipping-acceptance")
            state["step"] = 51
            state["wait_since"] = time.monotonic()
        elif step == 51:
            if time.monotonic() - state["wait_since"] < 1.5:
                return
            select_job("06_unchanged.mp4")
            assert next(j for j in window._jobs if j["source_name"] == "06_unchanged.mp4"
                        and j["target"] == window.presets[0].id)["plan"]["method"] == "copy"
            tab(0)
            scrollbar = window.inspection_scroll.verticalScrollBar()
            scrollbar.setFocus()
            QTest.keyClick(scrollbar, Qt.Key.Key_End)
            window.plan.setFocus()
            QTest.keyClick(window.plan, Qt.Key.Key_End, Qt.KeyboardModifier.ControlModifier)
            assert "Method: copy" in window.plan.toPlainText()
            capture("04-reviewed-copy-plan")
            state["step"] = 52
            state["wait_since"] = time.monotonic()
        elif step == 52:
            if time.monotonic() - state["wait_since"] < 1.5:
                return
            click(window.approve_button)
            if not all(j.get("approved") for j in window._jobs):
                fail("Native plan approval did not reach every ready output")
                return
            note("Approved all ready plans and started the real batch queue")
            state["step"] = 6
            click(window.start_button)
        elif step == 6:
            if {j["status"] for j in window._jobs} != {"complete"}:
                fail("At least one native-queue output failed: " + json.dumps([{k: j.get(k) for k in ("source_name", "target", "status", "error")} for j in window._jobs if j["status"] != "complete"]))
                return
            capture("06-twelve-checked-outputs")
            note("All twelve real output files completed with checks")
            if args.delivery:
                tab(2)
                state["step"] = 7
                click(window.verify_button)
            else:
                state["step"] = 9
                state["wait_since"] = time.monotonic()
        elif step == 7:
            if not window.output_report.toPlainText().startswith("READY TO DELIVER"):
                fail("The actual fresh native check did not report a ready delivery folder")
                return
            capture("07-fresh-output-check")
            note("Ran the fresh post-export checker through the native control")
            state["step"] = 8
            click(window.package_button)
        elif step == 8:
            if not window.output_report.toPlainText().startswith("Delivery ZIP created locally:"):
                fail("The actual native package action did not report a created ZIP")
                return
            capture("08-delivery-zip")
            note("Created the checked delivery ZIP through the native control")
            state["step"] = 9
            state["wait_since"] = time.monotonic()
        elif step == 9 and time.monotonic() - state["wait_since"] > (4 if args.inspect_only else 2):
            timer.stop()
            window.close()
            app.quit()

    timer = QTimer()
    def guarded_advance():
        try:
            advance()
        except BaseException as exc:
            fail(type(exc).__name__ + ": " + str(exc))
    timer.timeout.connect(guarded_advance)
    timer.start(200)
    result = app.exec()
    receipt = {"captured_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(), "process": process_identity(os.getpid()), "loaded_preset": state.get("loaded_preset"), "kind": "native imported-queue viewport inspection" if args.inspect_only else "continuous native Qt interaction and real FFmpeg exports", "source": str(ROOT / "fixtures" / "campaign"), "project": str(args.project), "recording": str(args.output), "screen": args.screen, "layout": layout_receipt, "elapsed_seconds": round(time.monotonic() - started, 3), "events": events, "failures": failures, "final_jobs": window._jobs}
    args.output.with_suffix(".json").write_text(json.dumps(receipt, indent=2))
    print(json.dumps({"recording": str(args.output), "failures": failures, "outputs": len(window._jobs), "elapsed_seconds": receipt["elapsed_seconds"]}))
    return 1 if failures else result


def supervise(args):
    if args.project.exists() or args.output.exists():
        raise SystemExit("Use a fresh project and recording path; existing evidence is preserved.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.preset_reuse and (args.preset_directory is None or args.preset_directory.exists()):
        raise SystemExit("Preset reuse needs a fresh --preset-directory outside the project and source folder.")
    source_files = list((ROOT / "fixtures/campaign").glob("*"))
    protected_sources = {str(path): file_identity(path) for path in source_files if path.is_file()}
    source_inputs = {str(path.relative_to(ROOT)): digest(path) for path in
                     [*(ROOT / "magic_encoder").glob("*.py"), Path(__file__)]}
    supervisor = {"started_at": dt.datetime.now(dt.timezone.utc).isoformat(), "source_inputs": source_inputs,
                  "sources_before": protected_sources, "children": [], "processes": [], "failures": []}
    processes = []
    log_path = args.output.with_suffix(".log")
    with log_path.open("wb") as log:
        readfd, writefd = os.pipe()
        xvfb = subprocess.Popen(["Xvfb", "-displayfd", str(writefd), "-screen", "0", args.screen + "x24", "-nolisten", "tcp"], pass_fds=(writefd,), stdout=log, stderr=log)
        processes.append(xvfb)
        os.close(writefd)
        try:
            if not select.select([readfd], [], [], 5)[0]:
                raise RuntimeError("The private native display did not start")
            with os.fdopen(readfd) as display_pipe:
                number = display_pipe.readline().strip()
            if not number.isdecimal() or xvfb.poll() is not None:
                raise RuntimeError("The private native display did not report a ready display number")
            display = ":" + number
            libs = ROOT / "vendor" / "runtime-libs"
            env = dict(os.environ, DISPLAY=display, QT_QPA_PLATFORM="xcb", LD_LIBRARY_PATH=str(libs) + (":" + os.environ["LD_LIBRARY_PATH"] if os.environ.get("LD_LIBRARY_PATH") else ""))
            if args.preset_directory:
                env["MAGIC_ENCODER_PRESET_DIR"] = str(args.preset_directory)
            wm = subprocess.Popen(["openbox"], env=env, stdout=log, stderr=log)
            processes.append(wm)
            origin = time.monotonic()
            supervisor["recording_started_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
            supervisor["event_origin_monotonic"] = origin
            env["MAGIC_ENCODER_DEMO_START_MONOTONIC"] = str(origin)
            recorder = subprocess.Popen(["/usr/bin/ffmpeg", "-nostdin", "-v", "error", "-n", "-f", "x11grab", "-framerate", "8", "-video_size", args.screen, "-i", display, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-threads", "1", "-pix_fmt", "yuv420p", str(args.output)], env=env, stdout=log, stderr=log)
            processes.append(recorder)
            supervisor["processes"] = [process_identity(value.pid) for value in processes]
            time.sleep(.75)
            if recorder.poll() is not None:
                raise RuntimeError("The real desktop recorder exited before the first GUI")
            child_args = [sys.executable, str(Path(__file__).resolve()), "--journey", "--project", str(args.project), "--output", str(args.output)]
            if args.delivery:
                child_args.append("--delivery")
            child_args.extend(["--screen", args.screen])
            if args.inspect_only:
                child_args.append("--inspect-only")
            if args.preset_reuse:
                child_args.append("--preset-reuse")
                save_args = [*child_args]
                save_args[save_args.index("--journey")] = "--save-preset-journey"
                first = subprocess.Popen(save_args, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=log)
                processes.append(first)
                supervisor["children"].append({"mode": "save", "identity": process_identity(first.pid)})
                first_stdout, _ = first.communicate(timeout=90)
                supervisor["children"][-1].update(exit_code=first.returncode, stdout=first_stdout.decode())
                if first.returncode:
                    raise RuntimeError("The first actual preset-save GUI failed: " + first_stdout.decode())
                time.sleep(1)
            child = subprocess.Popen(child_args, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=log)
            processes.append(child)
            supervisor["children"].append({"mode": "reuse-and-deliver" if args.preset_reuse else "journey",
                                            "identity": process_identity(child.pid)})
            stdout, _ = child.communicate(timeout=400)
            supervisor["children"][-1].update(exit_code=child.returncode, stdout=stdout.decode())
            print(stdout.decode())
            recorder.send_signal(signal.SIGINT)
            recorder.wait(timeout=15)
            supervisor["recorder_exit_code"] = recorder.returncode
            if child.returncode or recorder.returncode not in (0, 255):
                raise RuntimeError("Native GUI or recorder failed; inspect the retained logs and receipts")
            # FFmpeg's deliberate SIGINT stop commonly returns 255 after
            # writing a valid MP4 trailer. Check the actual whole recording.
            decoded = subprocess.run(["/usr/bin/ffmpeg", "-nostdin", "-v", "error", "-xerror",
                "-err_detect", "explode", "-threads", "2", "-i", str(args.output),
                "-map", "0:v:0", "-f", "null", "-"], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=180)
            if decoded.returncode or decoded.stderr.strip():
                raise RuntimeError("The continuous native recording failed its full decode check")
            probe = subprocess.run(["/usr/bin/ffprobe", "-v", "error", "-show_entries",
                "format=duration,size:stream=codec_name,width,height,r_frame_rate,nb_frames", "-of", "json",
                str(args.output)], check=True, capture_output=True, text=True, timeout=30)
            supervisor["recording_probe"] = json.loads(probe.stdout)
            supervisor["recording_full_decode_passed"] = True
            supervisor["status"] = "passed"
            return 0
        except BaseException as exc:
            supervisor.update(status="failed", error=str(exc))
            raise
        finally:
            for process in reversed(processes):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
            supervisor["sources_after"] = {str(path): file_identity(path) for path in source_files if path.is_file()}
            supervisor["sources_unchanged"] = protected_sources == supervisor["sources_after"]
            supervisor["source_inputs_after"] = {path: digest(ROOT / path) for path in source_inputs}
            supervisor["source_inputs_unchanged"] = source_inputs == supervisor["source_inputs_after"]
            supervisor["all_owned_processes_waited"] = all(process.returncode is not None for process in processes)
            supervisor["numeric_pids_absent"] = {str(process.pid): not Path(f"/proc/{process.pid}").exists() for process in processes}
            if not supervisor["sources_unchanged"] or not supervisor["source_inputs_unchanged"]:
                supervisor["status"] = "failed"
                supervisor["failures"].append("Original files or app/capture source changed during the native recording")
            if args.output.is_file():
                supervisor["recording"] = file_identity(args.output)
            supervisor["finished_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
            args.output.with_suffix(".supervisor.json").write_text(json.dumps(supervisor, indent=2) + "\n")
            if supervisor.get("status") != "passed":
                raise RuntimeError("Native capture failed; inspect " + str(args.output.with_suffix(".supervisor.json")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--delivery", action="store_true", help="Also recheck and package the actual exports")
    parser.add_argument("--screen", default="1440x1000", help="Native viewport, for example 1366x768")
    parser.add_argument("--inspect-only", action="store_true", help="Capture imported queue and visible controls without exporting")
    parser.add_argument("--journey", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--preset-reuse", action="store_true", help="Save a real named preset, close, then reuse it in a fresh GUI process")
    parser.add_argument("--preset-directory", type=Path, help="Fresh local writable preset library for this recording")
    parser.add_argument("--save-preset-journey", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not re.fullmatch(r"[1-9][0-9]{2,3}x[1-9][0-9]{2,3}", args.screen):
        parser.error("Screen must be WIDTHxHEIGHT")
    width, height = map(int, args.screen.split("x"))
    if not (640 <= width <= 3840 and 480 <= height <= 2160 and width % 2 == 0 and height % 2 == 0):
        parser.error("Use an even viewport from 640x480 to 3840x2160")
    args.project = args.project.resolve()
    args.output = args.output.resolve()
    if args.preset_directory is not None:
        args.preset_directory = args.preset_directory.resolve()
        if args.preset_directory == args.project or args.preset_directory.is_relative_to(args.project):
            parser.error("Keep the preset library outside the destination project")
        if args.preset_directory.is_relative_to(ROOT / "fixtures"):
            parser.error("Keep the preset library outside the original fixture folder")
    return save_preset_journey(args) if args.save_preset_journey else journey(args) if args.journey else supervise(args)


if __name__ == "__main__":
    raise SystemExit(main())
