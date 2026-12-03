"""Exercise selected-row requirements and repair using real Qt and local media."""
from __future__ import annotations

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
pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import QProcess, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox
from magic_encoder.core import Preset
from magic_encoder.ui import MainWindow, PresetEditor, configure_application

PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def identity(path):
    path = Path(path)
    return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "mtime_ns": path.stat().st_mtime_ns}


def reveal_action(window, button):
    """Scroll the actual details page before clicking a lower native action."""
    for scroll in (window.inspection_scroll, window.choices_scroll, window.sidebar_scroll):
        if scroll.widget().isAncestorOf(button):
            scroll.ensureWidgetVisible(button, 0, 6)
    QApplication.processEvents()
    assert button.visibleRegion().contains(button.rect()), button.text()


def make_media(path, color, size="160x96", duration=2):
    command = [shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-filter_threads", "1",
               "-f", "lavfi", "-i", f"color=c={color}:s={size}:r=30:d={duration}",
               "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration}",
               "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
               "-threads", "2", "-pix_fmt", "yuv420p", "-af", "volume=0.2", "-c:a", "aac",
               "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(path)]
    result = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, timeout=max(60, duration * 3))
    assert result.returncode == 0 and not result.stderr, result.stderr.decode("utf-8", "replace")
    return command


def run_replanning_journey(base, evidence=None, hold_ms=0):
    """Shared actual interaction driver for regression and continuous recording."""
    app = configure_application()
    app.setQuitOnLastWindowClosed(False)
    source = base / "Source files"
    source.mkdir()
    first = source / "01_earlier_success.mp4"
    second = source / "02_repaired_source.mp4"
    replacement = base / "authored-replacement.mp4"
    recipes = [make_media(first, "red"), make_media(second, "red"), make_media(replacement, "blue", "192x108")]
    for path in (first, second):
        path.with_suffix(".srt").write_text("1\n00:00:00,250 --> 00:00:01,500\nOriginal authored panel\n", encoding="utf-8")
    first_original = identity(first)
    events = []
    started = time.monotonic()
    failures = []
    window = MainWindow()
    window.presets[0] = Preset(id="native-replanning", name="Native delivery", width=180, height=320,
                                fps=30, duration_seconds=2, min_duration=1, max_duration=3)
    window._refresh_presets()
    window.preset_checks[1].setChecked(False)
    window.error = lambda title, message: failures.append(f"{title}: {message}")
    window.show()
    app.processEvents()

    def note(action):
        events.append({"elapsed_seconds": round(time.monotonic() - started, 3), "action": action})

    def pump(predicate, timeout=90):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            app.processEvents()
            QTest.qWait(15)
        app.processEvents()
        assert not failures, failures
        assert predicate(), f"Native operation timed out: {window._busy}"

    def idle():
        pump(lambda: not window._busy)

    def click(button):
        assert button.isEnabled(), button.text()
        reveal_action(window, button)
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def select(row):
        item = window.table.item(row, 0)
        window.table.scrollToItem(item)
        app.processEvents()
        QTest.mouseClick(window.table.viewport(), Qt.MouseButton.LeftButton,
                         pos=window.table.visualItemRect(item).center())

    def tab(index):
        bar = window.tabs.tabBar()
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(index).center())

    def capture(name):
        if evidence:
            evidence.mkdir(parents=True, exist_ok=True)
            assert window.grab().save(str(evidence / (name + ".png")))
        if hold_ms:
            QTest.qWait(hold_ms)

    try:
        window.project_path.setText(str(base / "Delivery project"))
        window.source_path.setFocus()
        QTest.keyClicks(window.source_path, str(source))
        QTest.keyClick(window.source_path, Qt.Key.Key_Return)
        idle()
        assert len(window._jobs) == 2
        first_id, second_id = [job["id"] for job in window._jobs]
        assert window.table.item(1, 0).toolTip() == str(second)
        note("Imported two actual local media files")
        capture("01-imported-two-rows")
        tab(1)
        click(window.approve_selected_button)
        click(window.start_button)
        idle()
        assert [job["status"] for job in window._jobs] == ["complete", "pending"]
        first_output = Path(window._jobs[0]["output"])
        first_output_before = identity(first_output)
        assert not window.edit_selected_button.isEnabled()
        assert not window.reinspect_button.isEnabled()
        note("Exported and checked the first output; completed row requirements are immutable")
        capture("02-earlier-output-complete")
        select(1)
        click(window.approve_selected_button)
        assert window._jobs[1]["approved"]
        before_edit_key = window._preview_key
        dialog_failures = []

        def edit_dialog():
            try:
                dialog = app.activeModalWidget()
                assert isinstance(dialog, PresetEditor)
                dialog.name.setText("Reviewed square campaign")
                dialog.width.setValue(216)
                dialog.height.setValue(270)
                dialog.fps.setText("25")
                dialog.fit.setCurrentIndex(dialog.fit.findData("crop"))
                app.processEvents()
                if evidence:
                    assert dialog.grab().save(str(evidence / "03-selected-requirements-dialog.png"))
                if hold_ms:
                    QTest.qWait(hold_ms)
                QTest.mouseClick(dialog.buttons.button(QDialogButtonBox.StandardButton.Save), Qt.MouseButton.LeftButton)
            except Exception as exc:
                dialog_failures.append(str(exc))
                if app.activeModalWidget():
                    app.activeModalWidget().reject()

        # Reveal the action before scheduling the modal callback. Processing
        # layout events while revealing a button could otherwise fire the
        # timer before the dialog exists on a busy machine.
        reveal_action(window, window.edit_selected_button)
        QTimer.singleShot(max(100, hold_ms), edit_dialog)
        QTest.mouseClick(window.edit_selected_button, Qt.MouseButton.LeftButton)
        idle()
        assert not dialog_failures, dialog_failures
        edited = window._jobs[1]
        assert edited["id"] == second_id and edited["preset"]["width"] == 216 and edited["preset"]["fps"] == 25
        assert not edited["approved"] and not window.start_button.isEnabled()
        assert window._preview_key != before_edit_key
        note("Edited the second queued row to 216x270 at 25 fps through the native dialog; prior approval cleared")
        capture("04-edited-plan-needs-approval")
        old_hash = edited["inspection"]["sha256"]
        old_key = window._preview_key
        shutil.copyfile(replacement, second)
        second.with_suffix(".srt").write_text("1\n00:00:00,500 --> 00:00:01,750\nRepaired blue panel\n", encoding="utf-8")
        second_repaired_identity = identity(second)
        click(window.reinspect_button)
        idle()
        assert len(window._jobs) == 2 and window._jobs[1]["id"] == second_id
        repaired = window._jobs[1]
        assert repaired["inspection"]["sha256"] != old_hash and repaired["inspection"]["sha256"] == second_repaired_identity["sha256"]
        assert repaired["preset"] == edited["preset"] and not repaired["approved"]
        assert window._preview_key != old_key
        pump(lambda: all(p is not None and p.state() == QProcess.ProcessState.NotRunning for p in (window._preview_process, window._fix_preview_process)), 20)
        for label in (window.preview, window.fix_preview):
            image = label.pixmap().toImage()
            assert not image.isNull()
            color = image.pixelColor(image.width() // 2, image.height() // 2)
            assert color.blue() > 220 and color.red() < 20 and color.green() < 20
        note("Repaired source and captions, reinspected the same row, and decoded new blue source/proposed previews")
        tab(0)
        capture("05-same-row-reinspected-blue-previews")
        tab(1)
        click(window.approve_selected_button)
        click(window.start_button)
        idle()
        assert all(job["status"] == "complete" for job in window._jobs)
        output = Path(window._jobs[1]["output"])
        probe = subprocess.run([shutil.which("ffprobe"), "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries", "stream=width,height,avg_frame_rate,nb_read_frames", "-of", "json", str(output)], capture_output=True, text=True, check=True, timeout=60)
        observed = json.loads(probe.stdout)["streams"][0]
        assert observed == {"width":216, "height":270, "avg_frame_rate":"25/1", "nb_read_frames":"50"}, observed
        assert "Repaired blue panel" in output.with_suffix(".srt").read_text()
        assert identity(first_output) == first_output_before
        assert identity(first) == first_original and identity(second) == second_repaired_identity
        assert window._jobs[0]["id"] == first_id
        note("Approved revised plan and independently decoded 216x270@25 output; earlier success hash/mtime preserved")
        capture("06-both-outputs-checked")
        return {"outcome":"pass", "events":events, "recipes":recipes, "elapsed_seconds":round(time.monotonic()-started,3),
                "first_job_id":first_id, "replanned_job_id":second_id, "row_count":len(window._jobs), "output_observation":observed,
                "first_output_identity":first_output_before, "final_jobs":window._jobs, "failures":failures,
                "scope":"Actual native import, selected-row dialog editing, source/caption reinspection, previews, approval and export. Independent system ffprobe output geometry/rate/frame-count check."}
    finally:
        if window._busy and window.session:
            for job in window._jobs:
                if job["status"] in ("running", "checking", "inspecting"):
                    window.session.cancel(job["id"])
            window.session.stop_after_current()
            idle()
        window.close()
        app.processEvents()


@pytest.mark.skipif(PHASE < 2, reason="Selected queued requirements and reinspection are hours4–8 work")
def test_native_edit_and_reinspect_preserve_prior_success():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Real local FFmpeg/ffprobe are required")
    evidence = os.environ.get("MAGIC_ENCODER_NATIVE_REPLANNING_EVIDENCE")
    with tempfile.TemporaryDirectory(prefix="magic-encoder-native-replanning-") as temporary:
        receipt = run_replanning_journey(Path(temporary), Path(evidence) if evidence else None)
        if evidence:
            (Path(evidence)/"receipt.json").write_text(json.dumps(receipt, indent=2, default=str)+"\n")


def owned_children():
    """Read only this process's direct children, including Qt worker threads."""
    children = set()
    for task in Path(f"/proc/{os.getpid()}/task").iterdir():
        try:
            children.update(int(value) for value in (task / "children").read_text().split())
        except (FileNotFoundError, ProcessLookupError):
            pass
    result = []
    for pid in children:
        try:
            stat = Path(f"/proc/{pid}/stat").read_text().split(")", 1)[1].split()
            command = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            result.append({"pid":pid, "start_ticks":stat[19], "command":command})
        except (FileNotFoundError, ProcessLookupError):
            pass
    return result


def same_child(child):
    try:
        stat = Path(f"/proc/{child['pid']}/stat").read_text().split(")", 1)[1].split()
        return stat[19] == child["start_ticks"]
    except (FileNotFoundError, ProcessLookupError):
        return False


def run_cancel_journey(base, evidence=None, hold_ms=0, long_source=None):
    """Cancel actual 600 s output decoding, retry, and cancel reinspection."""
    app = configure_application()
    app.setQuitOnLastWindowClosed(False)
    source = base / "Source files"
    source.mkdir()
    first, second = source / "01_earlier_success.mp4", source / "02_long_source.mp4"
    recipes = [make_media(first, "red", "64x64")]
    borrowed_identity = None
    if long_source:
        long_source = Path(long_source)
        borrowed_identity = identity(long_source)
        shutil.copyfile(long_source, second)
    else:
        recipes.append(make_media(second, "blue", "64x64", 600))
    originals = {str(path):identity(path) for path in (first, second)}
    window = MainWindow()
    window.presets[0] = Preset(id="native-cancel", name="Local 600 second check", width=64, height=64,
                                fps=30, duration_seconds=None, min_duration=.2, max_duration=600, require_captions=False)
    window._refresh_presets()
    window.preset_checks[1].setChecked(False)
    failures, events = [], []
    started = time.monotonic()
    window.error = lambda title, message: failures.append(f"{title}: {message}")
    window.show()
    app.processEvents()

    def note(action, **detail):
        events.append({"elapsed_seconds":round(time.monotonic()-started,3), "action":action, **detail})

    def pump(predicate, timeout=180):
        deadline = time.monotonic()+timeout
        while not predicate() and time.monotonic()<deadline:
            app.processEvents()
            # Qt's wait helper can retain the GIL and starve the Python PCM
            # inspector. Pump Qt explicitly, then release Python for its worker.
            time.sleep(.01)
        app.processEvents()
        assert not failures, failures
        assert predicate(), f"Native operation timed out: {window._busy}"

    def idle():
        pump(lambda:not window._busy)

    def click(button):
        assert button.isEnabled(), button.text()
        reveal_action(window, button)
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def select(row):
        item=window.table.item(row,0)
        window.table.scrollToItem(item)
        app.processEvents()
        QTest.mouseClick(window.table.viewport(), Qt.MouseButton.LeftButton, pos=window.table.visualItemRect(item).center())

    def capture(name):
        if evidence:
            evidence.mkdir(parents=True, exist_ok=True)
            assert window.grab().save(str(evidence/(name+".png")))
        if hold_ms:
            QTest.qWait(hold_ms)

    try:
        window.project_path.setText(str(base/"Delivery project"))
        window.source_path.setText(str(source))
        window.source_path.setFocus()
        QTest.keyClick(window.source_path,Qt.Key.Key_Return)
        idle()
        assert len(window._jobs)==2
        long_id=window._jobs[1]["id"]
        bar=window.tabs.tabBar()
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(1).center())
        click(window.approve_selected_button)
        click(window.start_button)
        idle()
        assert [j["status"] for j in window._jobs]==["complete","pending"]
        earlier=Path(window._jobs[0]["output"])
        earlier_identity=identity(earlier)
        note("Exported short earlier output; original 600 second source imported and retained")
        select(1)
        click(window.approve_selected_button)
        click(window.start_button)
        active=[]
        def checking_child_active():
            nonlocal active
            active=[child for child in owned_children() if "-show_frames" in child["command"] and str(base/"Delivery project"/".staging") in child["command"]]
            # The exact staging directory can also be named staging by a newer
            # core, so require this project's path and the output checking state.
            if not active:
                active=[child for child in owned_children() if "-show_frames" in child["command"] and str(base/"Delivery project") in child["command"]]
            return window._jobs[1]["status"]=="checking" and bool(active)
        pump(checking_child_active)
        assert window.cancel_button.isEnabled()
        note("Observed real ffprobe output frame decoding during native checking", children=active)
        capture("01-active-output-checking-before-cancel")
        cancelled_at=time.monotonic()
        click(window.cancel_button)
        idle()
        cancel_seconds=time.monotonic()-cancelled_at
        assert cancel_seconds<5, cancel_seconds
        assert window._jobs[1]["status"]=="cancelled"
        assert not Path(window._jobs[1]["output"]).exists()
        assert not any(same_child(child) for child in active)
        assert identity(earlier)==earlier_identity
        note("Cancelled output checking promptly with no committed partial output", cancel_seconds=round(cancel_seconds,3))
        capture("02-check-cancelled-earlier-success-preserved")
        click(window.retry_button)
        click(window.start_button)
        idle()
        assert window._jobs[1]["status"]=="complete"
        assert identity(earlier)==earlier_identity
        note("Retried the cancelled row and completed actual output checking without touching the earlier success")
        capture("03-safe-retry-two-checked-outputs")
        # A fresh pending row exercises WorkThread's intentional cancellation
        # signal separately from run(), which handles per-file cancellations.
        repair_source=base/"Source to reinspect"
        repair_source.mkdir()
        third=repair_source/"03_reinspect_source.mp4"
        shutil.copyfile(second,third)
        window.source_path.setText(str(repair_source))
        window.source_path.setFocus()
        QTest.keyClick(window.source_path,Qt.Key.Key_Return)
        idle()
        assert len(window._jobs)==3
        select(2)
        third_id=window._jobs[2]["id"]
        click(window.reinspect_button)
        pump(lambda:window._jobs[2]["status"]=="inspecting" and any("-show_frames" in child["command"] and str(third) in child["command"] for child in owned_children()))
        assert window.cancel_button.isEnabled()
        note("Observed source frame decoding in actual cancellable native reinspection")
        cancelled_at=time.monotonic()
        click(window.cancel_button)
        idle()
        reinspect_cancel_seconds=time.monotonic()-cancelled_at
        assert reinspect_cancel_seconds<5
        assert window._jobs[2]["id"]==third_id and window._jobs[2]["status"]=="cancelled"
        activity=window.activity.toPlainText()
        assert "Operation cancelled" in activity
        # There was no successful reinspection callback for the cancellation.
        assert "Source reinspected in the same queue row" not in activity
        assert identity(earlier)==earlier_identity
        note("Intentional reinspection cancellation returned without a modal error or success callback", cancel_seconds=round(reinspect_cancel_seconds,3))
        capture("04-reinspection-cancelled-without-modal")
        for path, before in originals.items():
            assert identity(path)==before
        if long_source:
            assert identity(long_source)==borrowed_identity
        return {"outcome":"pass", "scope":"Actual native600second output checking cancellation, safe retry, separate source reinspection cancellation, exact child reaping and earlier output preservation.",
                "elapsed_seconds":round(time.monotonic()-started,3), "events":events, "recipes":recipes, "long_job_id":long_id,
                "cancel_seconds":cancel_seconds,"reinspect_cancel_seconds":reinspect_cancel_seconds,"prior_success_identity":earlier_identity,
                "original_identities":originals,"borrowed_source_identity":borrowed_identity,"final_jobs":window._jobs,"failures":failures}
    finally:
        if window._busy and window.session:
            for job in window._jobs:
                if job["status"] in ("running","checking","inspecting"):
                    window.session.cancel(job["id"])
            window.session.stop_after_current()
            idle()
        window.close()
        app.processEvents()


@pytest.mark.skipif(PHASE<2 or not Path("/proc").is_dir(), reason="Native real-process cancellation, hours4–8 Linux integration")
def test_native_checking_cancel_retry_and_reinspection_cancel():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Real local FFmpeg/ffprobe are required")
    with tempfile.TemporaryDirectory(prefix="magic-encoder-native-cancel-") as temporary:
        run_cancel_journey(Path(temporary))


@pytest.mark.skipif(PHASE<2, reason="Reviewed choice loading validation, hours4–8")
def test_invalid_loaded_choices_preserve_cached_choices_and_all_rows(monkeypatch):
    from magic_encoder.core import EncoderSession
    from PySide6.QtWidgets import QFileDialog
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Real local FFmpeg/ffprobe are required")
    app=configure_application()
    app.setQuitOnLastWindowClosed(False)
    with tempfile.TemporaryDirectory(prefix="magic-encoder-native-choices-") as temporary:
        base=Path(temporary)
        source=base/"Source files"
        source.mkdir()
        make_media(source/"01_first.mp4","red")
        shutil.copyfile(source/"01_first.mp4",source/"02_second.mp4")
        invalid=base/"invalid-choices.json"
        invalid.write_text(json.dumps({"01_first.mp4":{"caption_offset_ms":100},"02_second.mp4":{"caption_offset_ms":"wrong type"}}))
        window=MainWindow()
        failures=[]
        window.error=lambda title,message:failures.append(f"{title}: {message}")
        window.session=EncoderSession(base/"Delivery project")
        window._project=base/"Delivery project"
        window._source=source
        preset=Preset(id="choice-validation",name="Choice validation",width=160,height=96,fps=30,
                      duration_seconds=2,min_duration=1,max_duration=3,require_captions=True)
        window.session.import_folder(source,[preset])
        window.refresh_jobs()
        assert all(job["status"]=="blocked" for job in window._jobs)
        assert not window.approve_selected_button.isEnabled()
        window.approve_selected()
        assert "No approval changed" in window.activity.toPlainText()
        cached={"01_first.mp4":{"caption_offset_ms":0,"caption_reference":"Previous approved local reference"}}
        window._adjustments=cached.copy()
        before=window.session.jobs()
        monkeypatch.setattr(QFileDialog,"getOpenFileName",lambda *args,**kwargs:(str(invalid),"JSON files (*.json)"))
        try:
            window.load_adjustments()
            app.processEvents()
            assert not window._busy
            assert len(failures)==1 and "Caption offset" in failures[0]
            assert window._adjustments==cached
            assert window.session.jobs()==before
            assert window.adjustment_note.text()=="No timing references loaded"
        finally:
            window.close()
            app.processEvents()


@pytest.mark.skipif(PHASE<2, reason="Selected-row action layout, hours4–8")
def test_selected_row_actions_fit_small_supported_viewport():
    from PySide6.QtCore import QPoint,QRect
    app=configure_application()
    app.setQuitOnLastWindowClosed(False)
    window=MainWindow()
    try:
        for width,height,minimum_rows in ((1344,720,3),(1060,700,2)):
            window.resize(width,height)
            window.show()
            for page in (0,1):
                window.tabs.setCurrentIndex(page)
                app.processEvents()
                assert (window.width(),window.height())==(width,height)
                assert window.table.viewport().height()>=minimum_rows*53
                for name in ("approve_button","cancel_button","retry_button","pause_button","start_button","edit_selected_button","reinspect_button"):
                    button=getattr(window,name)
                    rect=QRect(button.mapTo(window,QPoint()),button.size())
                    assert button.isVisible() and window.rect().contains(rect), (name,rect)
    finally:
        window.close()
        app.processEvents()
