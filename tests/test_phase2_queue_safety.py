"""Publication and operation races using real authored media.

The barriers hold a real inspection/check result, or the actual owner file's
close, just before publication. They do not substitute media observations or
encoder results. Each scenario owns a subprocess group so a locking regression
cannot hang the test runner or leave its media children running.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

from magic_encoder import core

ROOT = Path(__file__).resolve().parents[1]
PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def identity(folder):
    return {p.relative_to(folder).as_posix(): [hashlib.sha256(p.read_bytes()).hexdigest(),
            p.stat().st_mtime_ns] for p in folder.rglob("*") if p.is_file()}


def execute(command):
    return subprocess.run(command, check=True, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60)


def author(path, size):
    execute(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1",
        "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d=2", "-f", "lavfi", "-i",
        "sine=frequency=440:sample_rate=48000:duration=2", "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "ultrafast", "-threads:v", "2", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-threads:a", "2", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart", str(path)])


class Boundary:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.results = []
        self.errors = []
        self.thread = None

    def hold(self):
        self.entered.set()
        if not self.release.wait(25):
            raise AssertionError("Test did not release its real operation boundary")

    def start(self, operation):
        def run():
            try:
                self.results.append(operation())
            except BaseException as error:
                self.errors.append(error)
        self.thread = threading.Thread(target=run)
        self.thread.start()
        if not self.entered.wait(20):
            self.release.set()
            self.thread.join(5)
            raise AssertionError(f"Real operation did not reach the boundary: {self.errors}")

    def finish(self):
        self.release.set()
        self.thread.join(10)
        if self.thread.is_alive():
            raise AssertionError("Real operation remained blocked after releasing the test barrier")


def independently_check(job):
    assert job["status"] == "complete", job
    output = Path(job["output"])
    data = json.loads(execute(["ffprobe", "-v", "error", "-threads", "2", "-count_frames",
        "-show_entries", "stream=codec_type,codec_name,width,height,nb_read_frames,sample_rate,channels",
        "-of", "json", str(output)]).stdout)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    audio = next(s for s in data["streams"] if s["codec_type"] == "audio")
    assert len(data["streams"]) == 2, data
    assert (video["codec_name"], video["width"], video["height"], int(video["nb_read_frames"])) == (
        "h264", 160, 90, 60), data
    assert (audio["codec_name"], int(audio["sample_rate"]), audio["channels"]) == ("aac", 48000, 2), data
    return {"job_id": job["id"], "video_frames": 60, "geometry": [160, 90],
            "sha256": hashlib.sha256(output.read_bytes()).hexdigest()}


def rejection_observations(session, pending_id, source, preset, receipt, receipt_path):
    """Public calls must fail promptly while another operation reserves state."""
    actions = [
        ("import", lambda: session.import_folder(source, [preset])),
        ("approve", lambda: session.approve()),
        ("run", lambda: session.run()),
        ("verify", lambda: session.verify_delivery()),
        ("package", lambda: session.package_zip()),
        ("close", lambda: session.close()),
    ]
    if pending_id:
        actions.extend([
            ("edit", lambda: session.update_job(pending_id, {"caption_offset_ms": 0})),
            ("reinspect", lambda: session.reinspect_job(pending_id)),
        ])
    receipt["competing_operations"] = []
    for name, action in actions:
        began = time.monotonic()
        observed = {"operation": name, "rejected": False}
        try:
            action()
        except core.EncoderError as error:
            observed.update(rejected=True, error=str(error))
        except Exception as error:
            observed["unexpected_error"] = type(error).__name__ + ": " + str(error)
        observed["elapsed_seconds"] = time.monotonic() - began
        receipt["competing_operations"].append(observed)
        receipt_path.write_text(json.dumps(receipt, indent=2) + "\n")


def interrupt_reinspection_child(workspace, job_id):
    """Expose a real, unpublished inspection before the controller kills us."""
    real_inspect = core.inspect_media

    def completed_inspection(path, *args, **kwargs):
        result = real_inspect(path, *args, **kwargs)
        saved = next(job for job in session.jobs() if job["id"] == job_id)
        (workspace / "interruption-ready.json").write_text(json.dumps({
            "pid": os.getpid(), "saved_status": saved["status"],
            "saved_source_sha256": saved["inspection"]["sha256"],
            "completed_inspection_sha256": result["sha256"]}, indent=2) + "\n")
        # No media child remains at this publication boundary. The owned group
        # kill tests persisted queue recovery; parent-only decoder lifetime is
        # a separate phase3 obligation.
        while True:
            signal.pause()

    with core.EncoderSession(workspace / "Delivery project") as session:
        with patch.object(core, "inspect_media", completed_inspection):
            session.reinspect_job(job_id)


def scenario(kind, workspace):
    source = workspace / "Authored originals"
    source.mkdir()
    authored = workspace / "authored.mp4"
    author(authored, "160x90")
    caption = b"1\n00:00:00,250 --> 00:00:01,500\nAuthored regression caption\n"
    names = ("01_complete", "02_pending", "03_pending", "04_cancelled", "05_blocked") \
        if kind == "bulk_approval_atomicity" else ("01_complete", "02_pending")
    for name in names:
        shutil.copyfile(authored, source / (name + ".mp4"))
        if name != "05_blocked":
            (source / (name + ".srt")).write_bytes(caption)
    preset = core.Preset(id="safety-contract", name="Local authored regression", width=160, height=90,
                         fps=30, duration_seconds=2, min_duration=1, max_duration=3)
    project = workspace / "Delivery project"
    receipt_path = workspace / "scenario-receipt.json"
    receipt = {"scenario": kind, "source_preserved": False}
    session = core.EncoderSession(project)
    boundary = Boundary()
    try:
        rows = session.import_folder(source, [preset], {
            p.name: {"captions_reviewed": True} for p in source.glob("*.mp4")})
        first_id, second_id = [row["id"] for row in rows][:2]
        session.approve()
        if kind in ("cancel_publish", "verify_reservation", "restart_reinspection", "close_cancel_race", "pending_selection", "bulk_approval_atomicity"):
            def stop_first(event):
                if event.get("job_id") == first_id and event.get("status") == "complete":
                    session.stop_after_current()
            session.run(stop_first)
        else:
            session.run()
        before = {job["id"]: job for job in session.jobs()}
        for job in before.values():
            if job["status"] == "complete":
                independently_check(job)
        retained = {job_id: identity(Path(job["output"]).parent) for job_id, job in before.items()
                    if job["status"] == "complete"}
        originals = identity(source)

        if kind == "cancel_publish":
            replacement = workspace / "replacement.mp4"
            author(replacement, "192x108")
            repaired = source / "02_pending.mp4"
            shutil.copyfile(replacement, repaired)
            repaired.with_suffix(".srt").write_bytes(caption.replace(b"Authored", b"Repaired"))
            originals = identity(source)
            real_inspect = core.inspect_media

            def hold_real_result(path, *args, **kwargs):
                result = real_inspect(path, *args, **kwargs)
                if Path(path) == repaired:
                    receipt["completed_real_inspection_sha256"] = result["sha256"]
                    boundary.hold()
                return result

            with patch.object(core, "inspect_media", hold_real_result):
                boundary.start(lambda: session.reinspect_job(second_id))
                began = time.monotonic()
                session.cancel(second_id)
                receipt["cancel_call_seconds"] = time.monotonic() - began
                boundary.finish()
            cancelled = next(job for job in session.jobs() if job["id"] == second_id)
            receipt["worker_error_types"] = [type(error).__name__ for error in boundary.errors]
            receipt["cancelled_status"] = cancelled["status"]
            receipt["old_inspection_preserved"] = cancelled["inspection"] == before[second_id]["inspection"]
            receipt["old_plan_preserved"] = cancelled["plan"] == before[second_id]["plan"]
            receipt["no_output_committed_on_cancel"] = not Path(cancelled["output"]).exists()
            receipt["approval_cleared"] = not cancelled["approved"]
            # A fresh explicit inspection can recover the same row. A stale
            # successful result from the cancelled worker must never win later.
            updated = session.reinspect_job(second_id)
            assert updated["id"] == second_id
            assert updated["inspection"]["sha256"] == hashlib.sha256(repaired.read_bytes()).hexdigest()
            assert not updated["approved"]
            session.approve(second_id)
            session.run()
            receipt["repaired_caption_matches"] = Path(updated["output"]).with_suffix(".srt").read_bytes() == repaired.with_suffix(".srt").read_bytes()
        elif kind == "restart_reinspection":
            replacement = workspace / "replacement.mp4"
            author(replacement, "192x108")
            repaired = source / "02_pending.mp4"
            shutil.copyfile(replacement, repaired)
            originals = identity(source)
            session.close()
            child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()),
                "--interrupt-reinspection", str(workspace), second_id], cwd=ROOT,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, start_new_session=True)
            ready = workspace / "interruption-ready.json"
            try:
                deadline = time.monotonic() + 20
                while not ready.exists() and time.monotonic() < deadline and child.poll() is None:
                    time.sleep(.02)
                if not ready.exists():
                    raise AssertionError("Child never reached the real reinspection publication boundary")
                receipt["interruption"] = json.loads(ready.read_text())
                assert receipt["interruption"]["pid"] == child.pid
                assert receipt["interruption"]["saved_status"] == "inspecting"
                assert child.poll() is None
                os.killpg(child.pid, signal.SIGKILL)
                stdout, stderr = child.communicate(timeout=5)
                receipt["interrupted_child_returncode"] = child.returncode
                (workspace / "interrupted-child-stdout.txt").write_text(stdout)
                (workspace / "interrupted-child-stderr.txt").write_text(stderr)
            finally:
                if child.poll() is None:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=5)
                for stream in (child.stdout, child.stderr):
                    if stream and not stream.closed:
                        stream.close()
            session = core.EncoderSession(project)
            recovered = next(job for job in session.jobs() if job["id"] == second_id)
            receipt["recovered_status"] = recovered["status"]
            receipt["old_source_hash_retained"] = recovered["inspection"]["sha256"] == before[second_id]["inspection"]["sha256"]
            receipt["old_observed_geometry_retained"] = recovered["inspection"]["video"]["decoded_geometry"] == before[second_id]["inspection"]["video"]["decoded_geometry"]
            receipt["preset_and_choices_retained"] = all(recovered[key] == before[second_id][key]
                for key in ("id", "target", "preset", "adjustments"))
            receipt["recovery_requires_inspection"] = not recovered["plan"]["ready"] and not recovered["approved"]
            receipt["approval_does_not_bypass_reinspection"] = session.approve(second_id) == 0
            edited = session.update_job(second_id, {"caption_offset_ms": 0})
            receipt["edit_does_not_bypass_reinspection"] = not edited["plan"]["ready"] and not edited["approved"]
            session.run()
            receipt["no_output_before_fresh_inspection"] = not Path(edited["output"]).exists()
            updated = session.reinspect_job(second_id)
            assert updated["id"] == second_id
            assert updated["inspection"]["sha256"] == hashlib.sha256(repaired.read_bytes()).hexdigest()
            assert not updated["approved"]
            session.approve(second_id)
            session.run()
        elif kind in ("verify_reservation", "package_reservation"):
            real_check = session._check_output
            held = False

            def hold_real_check(*args, **kwargs):
                nonlocal held
                result = real_check(*args, **kwargs)
                if not held:
                    held = True
                    assert result["ok"], result
                    receipt["real_output_check_passed_before_barrier"] = True
                    boundary.hold()
                return result

            with patch.object(session, "_check_output", hold_real_check):
                boundary.start(session.verify_delivery if kind == "verify_reservation" else session.package_zip)
                rejection_observations(session, second_id if kind == "verify_reservation" else None,
                                       source, preset, receipt, receipt_path)
                # Rejected close must retain the cross-process project lock.
                try:
                    another = core.EncoderSession(project)
                except core.EncoderError:
                    receipt["owner_lock_retained"] = True
                else:
                    receipt["owner_lock_retained"] = False
                    another.close()
                boundary.finish()
            receipt["worker_errors"] = [repr(error) for error in boundary.errors]
            if kind == "verify_reservation":
                receipt["verify_result_correctly_incomplete"] = bool(boundary.results) and not boundary.results[0]["ok"]
                receipt["pending_row_unchanged"] = next(j for j in session.jobs() if j["id"] == second_id) == before[second_id]
                session.run()
            else:
                archive_path = Path(boundary.results[0])
                with zipfile.ZipFile(archive_path) as archive:
                    receipt["zip_crc_passed"] = archive.testzip() is None
                    receipt["zip_media_hashes_match"] = all(
                        hashlib.sha256(archive.read(job["output_relative"])).hexdigest() == job["output_sha256"]
                        for job in session.jobs())
        elif kind == "bulk_approval_atomicity":
            by_name = {job["source_name"]: job for job in session.jobs()}
            third_id = by_name["03_pending.mp4"]["id"]
            cancelled_id = by_name["04_cancelled.mp4"]["id"]
            session.cancel(cancelled_id)
            for job_id in (second_id, third_id):
                session.update_job(job_id, {"caption_offset_ms": 0})
            baseline = session.jobs()
            with sqlite3.connect(session.database) as database:
                event_rows = database.execute("SELECT id,at,job_id,action,detail FROM events ORDER BY id").fetchall()
                # The trigger is a real persistent database failure injector,
                # visible to the application's independent SQLite connection.
                # Job IDs are application-generated lowercase hexadecimal.
                assert all(c in "0123456789abcdef" for c in third_id)
                database.execute("CREATE TRIGGER authored_approval_abort BEFORE INSERT ON events "
                    "WHEN NEW.action='plan_approved' AND NEW.job_id='" + third_id + "' "
                    "BEGIN SELECT RAISE(ABORT,'Authored mid-batch approval failure'); END")
            receipt["approval_failure"] = None
            try:
                session.approve()
            except sqlite3.Error as error:
                receipt["approval_failure"] = {"type": type(error).__name__, "message": str(error)}
            finally:
                with sqlite3.connect(session.database) as database:
                    after_failure_events = database.execute("SELECT id,at,job_id,action,detail FROM events ORDER BY id").fetchall()
                    database.execute("DROP TRIGGER authored_approval_abort")
            receipt["failed_bulk_approval_left_jobs_unchanged"] = session.jobs() == baseline
            receipt["failed_bulk_approval_left_events_unchanged"] = after_failure_events == event_rows
            receipt["bulk_approval_count_after_removing_failure"] = session.approve()
            after_approval = {job["id"]: job for job in session.jobs()}
            eligible = {second_id, third_id}
            receipt["excluded_rows_unchanged"] = all(after_approval[job["id"]] == job
                for job in baseline if job["id"] not in eligible)
            receipt["eligible_rows_approved"] = all(after_approval[job_id]["approved"] for job_id in eligible)
            receipt["approval_fingerprints"] = {job_id: after_approval[job_id].get("approval_fingerprint") for job_id in eligible}
            with sqlite3.connect(session.database) as database:
                receipt["new_approval_events"] = [dict(zip(("job_id", "action", "detail"), row)) for row in
                    database.execute("SELECT job_id,action,detail FROM events WHERE id>? ORDER BY id", (event_rows[-1][0],))]
            receipt["one_event_per_eligible_job"] = (
                len(receipt["new_approval_events"]) == len(eligible)
                and {row["job_id"] for row in receipt["new_approval_events"]} == eligible
                and all(row["action"] == "plan_approved" and row["detail"] for row in receipt["new_approval_events"]))
            # Actual exports must accept those persisted frozen fingerprints.
            session.run()
            receipt["excluded_statuses_after_run"] = {job["source_name"]: job["status"]
                for job in session.jobs() if job["id"] not in eligible and job["id"] != first_id}
        elif kind == "pending_selection":
            real_get = session._get
            real_run_job = session._run_job
            held = False
            cancel_done = threading.Event()
            cancel_started = threading.Event()
            cancel_errors = []

            def hold_selected_snapshot(job_id):
                nonlocal held
                result = real_get(job_id)
                if job_id == second_id and not held:
                    held = True
                    boundary.hold()
                return result

            def wait_for_requested_cancel(*args, **kwargs):
                if not cancel_done.wait(5):
                    raise AssertionError("Pending cancellation could not complete before real export")
                return real_run_job(*args, **kwargs)

            def cancel_selected():
                cancel_started.set()
                try:
                    session.cancel(second_id)
                except BaseException as error:
                    cancel_errors.append(error)
                finally:
                    cancel_done.set()

            with patch.object(session, "_get", hold_selected_snapshot), \
                    patch.object(session, "_run_job", wait_for_requested_cancel):
                boundary.start(session.run)
                cancelling = threading.Thread(target=cancel_selected)
                cancelling.start()
                assert cancel_started.wait(5)
                receipt["cancel_returned_before_selection_released"] = cancel_done.wait(.2)
                boundary.finish()
                cancelling.join(5)
                assert not cancelling.is_alive(), "Pending cancellation did not finish"
            cancelled = next(job for job in session.jobs() if job["id"] == second_id)
            receipt["cancel_errors"] = [repr(error) for error in cancel_errors]
            receipt["run_errors"] = [repr(error) for error in boundary.errors]
            receipt["selected_row_cancelled"] = cancelled["status"] == "cancelled"
            receipt["no_output_committed_after_pending_cancel"] = not Path(cancelled["output"]).exists()
            session.retry(second_id)
            session.approve(second_id)
            session.run()
        elif kind == "close_cancel_race":
            real_record = session._record

            def hold_cancel_event(action, *args, **kwargs):
                if action == "cancelled_pending":
                    boundary.hold()
                return real_record(action, *args, **kwargs)

            close_done = threading.Event()
            close_started = threading.Event()
            close_errors = []

            def close_concurrently():
                close_started.set()
                try:
                    session.close()
                except BaseException as error:
                    close_errors.append(error)
                finally:
                    close_done.set()

            with patch.object(session, "_record", hold_cancel_event):
                boundary.start(lambda: session.cancel(second_id))
                closing = threading.Thread(target=close_concurrently)
                closing.start()
                assert close_started.wait(5)
                receipt["close_completed_while_cancel_unpublished"] = close_done.wait(2)
                try:
                    another = core.EncoderSession(project)
                except core.EncoderError:
                    receipt["owner_retained_until_cancel_published"] = True
                else:
                    receipt["owner_retained_until_cancel_published"] = False
                    another.close()
                boundary.finish()
                closing.join(5)
                assert not closing.is_alive(), "Close did not finish after cancellation was released"
            receipt["cancel_errors"] = [repr(error) for error in boundary.errors]
            receipt["close_errors"] = [repr(error) for error in close_errors]
            session = core.EncoderSession(project)
            with sqlite3.connect(session.database) as database:
                receipt["cancel_event_recorded"] = database.execute(
                    "SELECT count(*) FROM events WHERE job_id=? AND action='cancelled_pending'", (second_id,)
                ).fetchone()[0] == 1
            cancelled = next(job for job in session.jobs() if job["id"] == second_id)
            receipt["cancelled_status_retained"] = cancelled["status"] == "cancelled"
            session.retry(second_id)
            session.approve(second_id)
            session.run()
        elif kind == "close_reservation":
            real_owner = session._owner

            class OwnerBoundary:
                def close(self):
                    boundary.hold()
                    real_owner.close()

                def __getattr__(self, name):
                    return getattr(real_owner, name)

            with patch.object(session, "_owner", OwnerBoundary()):
                boundary.start(session.close)
                rejection_observations(session, None, source, preset, receipt, receipt_path)
                boundary.finish()
            receipt["worker_errors"] = [repr(error) for error in boundary.errors]
            with core.EncoderSession(project) as reopened:
                receipt["reopened_outputs"] = [independently_check(job) for job in reopened.jobs()]
            receipt["closed_session_rejects_reads"] = False
            try:
                session.jobs()
            except core.EncoderError:
                receipt["closed_session_rejects_reads"] = True
        else:
            raise AssertionError(kind)

        if kind != "close_reservation":
            receipt["final_outputs"] = [independently_check(job) for job in session.jobs()
                if kind != "bulk_approval_atomicity" or job["status"] == "complete"]
        receipt["successful_output_files_preserved"] = all(
            identity(Path(before[job_id]["output"]).parent) == files for job_id, files in retained.items())
        receipt["source_preserved"] = identity(source) == originals
        return receipt
    finally:
        boundary.release.set()
        if boundary.thread and boundary.thread.is_alive():
            boundary.thread.join(10)
        if not session._closed:
            session.close()
        receipt_path.write_text(json.dumps(receipt, indent=2) + "\n")


@unittest.skipUnless(PHASE >= 2 and os.name == "posix", "Queue publication and operation reservation, hours 4–8")
class Phase2QueueSafetyTests(unittest.TestCase):
    def run_scenario(self, kind):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("System FFmpeg authors and independently decodes the real media")
        workspace = Path(tempfile.mkdtemp(prefix="magic-encoder-phase2-safety-" + kind + "-"))
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--scenario", kind, str(workspace)],
            cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, start_new_session=True)
        try:
            stdout, stderr = process.communicate(timeout=90)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            stdout, stderr = process.communicate(timeout=5)
            (workspace / "scenario-stdout.txt").write_text(stdout)
            (workspace / "scenario-stderr.txt").write_text(stderr)
            self.fail(f"Queue operation blocked. Owned scenario group terminated; retained at {workspace}")
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)
            for stream in (process.stdout, process.stderr):
                if stream and not stream.closed:
                    stream.close()
        (workspace / "scenario-stdout.txt").write_text(stdout)
        (workspace / "scenario-stderr.txt").write_text(stderr)
        # Opt-in compact receipts survive removal of successful generated media.
        # Normal regression runs do not write into the repository.
        if os.environ.get("MAGIC_ENCODER_SAFETY_RECEIPTS"):
            evidence = Path(os.environ["MAGIC_ENCODER_SAFETY_RECEIPTS"]) / kind
            evidence.mkdir(parents=True, exist_ok=False)
            for name in ("scenario-receipt.json", "scenario-stdout.txt", "scenario-stderr.txt"):
                if (workspace / name).is_file():
                    shutil.copyfile(workspace / name, evidence / name)
        self.assertEqual(process.returncode, 0, f"Scenario retained at {workspace}: {stderr[-2500:]}")
        receipt = json.loads((workspace / "scenario-receipt.json").read_text())
        self.assertTrue(receipt["source_preserved"], workspace)
        self.assertTrue(receipt["successful_output_files_preserved"], workspace)
        return workspace, receipt

    def test_cancel_after_reinspection_decodes_cannot_publish_or_reapprove_stale_result(self):
        workspace, receipt = self.run_scenario("cancel_publish")
        self.assertEqual(receipt["worker_error_types"], ["Cancelled"], workspace)
        self.assertEqual(receipt["cancelled_status"], "cancelled", workspace)
        self.assertLess(receipt["cancel_call_seconds"], 2, workspace)
        for key in ("old_inspection_preserved", "old_plan_preserved", "no_output_committed_on_cancel",
                    "approval_cleared", "repaired_caption_matches"):
            self.assertTrue(receipt[key], f"{key}: retained at {workspace}")
        self.assertEqual(len(receipt["final_outputs"]), 2)
        shutil.rmtree(workspace)

    def assert_reserved(self, kind):
        workspace, receipt = self.run_scenario(kind)
        self.assertEqual(receipt["worker_errors"], [], workspace)
        for attempt in receipt["competing_operations"]:
            with self.subTest(operation=attempt["operation"]):
                self.assertTrue(attempt["rejected"], f"{attempt}: retained at {workspace}")
                self.assertLess(attempt["elapsed_seconds"], 2, workspace)
        if kind == "verify_reservation":
            self.assertTrue(receipt["verify_result_correctly_incomplete"], workspace)
            self.assertTrue(receipt["pending_row_unchanged"], workspace)
        if kind in ("verify_reservation", "package_reservation"):
            self.assertTrue(receipt["owner_lock_retained"], workspace)
            self.assertTrue(receipt["real_output_check_passed_before_barrier"], workspace)
        if kind == "package_reservation":
            self.assertTrue(receipt["zip_crc_passed"], workspace)
            self.assertTrue(receipt["zip_media_hashes_match"], workspace)
        if kind == "close_reservation":
            self.assertTrue(receipt["closed_session_rejects_reads"], workspace)
            self.assertEqual(len(receipt["reopened_outputs"]), 2)
        shutil.rmtree(workspace)

    def test_fresh_verification_reserves_queue_until_real_checks_are_published(self):
        self.assert_reserved("verify_reservation")

    def test_packaging_reserves_queue_through_its_nested_real_verification(self):
        self.assert_reserved("package_reservation")

    def test_close_reserves_queue_until_owner_lock_is_released(self):
        self.assert_reserved("close_reservation")


    def test_interrupted_reinspection_recovers_same_row_and_requires_a_fresh_inspection(self):
        workspace, receipt = self.run_scenario("restart_reinspection")
        self.assertEqual(receipt["interrupted_child_returncode"], -signal.SIGKILL, workspace)
        self.assertNotEqual(receipt["recovered_status"], "inspecting", workspace)
        for key in ("old_source_hash_retained", "old_observed_geometry_retained", "preset_and_choices_retained",
                    "recovery_requires_inspection", "approval_does_not_bypass_reinspection",
                    "edit_does_not_bypass_reinspection", "no_output_before_fresh_inspection"):
            self.assertTrue(receipt[key], f"{key}: retained at {workspace}")
        self.assertNotEqual(receipt["interruption"]["saved_source_sha256"],
                            receipt["interruption"]["completed_inspection_sha256"], workspace)
        self.assertEqual(len(receipt["final_outputs"]), 2)
        shutil.rmtree(workspace)


    def test_close_keeps_project_owner_until_an_inflight_cancel_is_durable(self):
        workspace, receipt = self.run_scenario("close_cancel_race")
        self.assertFalse(receipt["close_completed_while_cancel_unpublished"], workspace)
        for key in ("owner_retained_until_cancel_published", "cancel_event_recorded", "cancelled_status_retained"):
            self.assertTrue(receipt[key], f"{key}: retained at {workspace}")
        self.assertEqual(receipt["cancel_errors"], [], workspace)
        self.assertEqual(receipt["close_errors"], [], workspace)
        self.assertEqual(len(receipt["final_outputs"]), 2)
        shutil.rmtree(workspace)


    def test_cancel_between_pending_selection_and_registration_is_not_lost(self):
        workspace, receipt = self.run_scenario("pending_selection")
        self.assertEqual(receipt["cancel_errors"], [], workspace)
        self.assertEqual(receipt["run_errors"], [], workspace)
        self.assertTrue(receipt["selected_row_cancelled"], workspace)
        self.assertTrue(receipt["no_output_committed_after_pending_cancel"], workspace)
        self.assertEqual(len(receipt["final_outputs"]), 2)
        shutil.rmtree(workspace)


    def test_bulk_approval_rolls_back_jobs_and_individual_events_on_mid_batch_database_error(self):
        workspace, receipt = self.run_scenario("bulk_approval_atomicity")
        self.assertIsNotNone(receipt["approval_failure"], workspace)
        self.assertIn("Authored mid-batch approval failure", receipt["approval_failure"]["message"], workspace)
        for key in ("failed_bulk_approval_left_jobs_unchanged", "failed_bulk_approval_left_events_unchanged",
                    "excluded_rows_unchanged", "eligible_rows_approved", "one_event_per_eligible_job"):
            self.assertTrue(receipt[key], f"{key}: retained at {workspace}")
        self.assertEqual(receipt["bulk_approval_count_after_removing_failure"], 2, workspace)
        self.assertTrue(all(isinstance(value, str) and len(value) == 64
                            for value in receipt["approval_fingerprints"].values()), workspace)
        self.assertEqual(receipt["excluded_statuses_after_run"],
                         {"04_cancelled.mp4": "cancelled", "05_blocked.mp4": "blocked"}, workspace)
        self.assertEqual(len(receipt["final_outputs"]), 3)
        shutil.rmtree(workspace)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--interrupt-reinspection":
        interrupt_reinspection_child(Path(sys.argv[2]), sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == "--scenario":
        destination = Path(sys.argv[3])
        result = scenario(sys.argv[2], destination)
        (destination / "scenario-receipt.json").write_text(json.dumps(result, indent=2) + "\n")
    else:
        unittest.main()
