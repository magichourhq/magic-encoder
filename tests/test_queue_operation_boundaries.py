"""Public queue mutations must reject concurrent changes without losing cancel."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest

from magic_encoder import core

ROOT = Path(__file__).resolve().parents[1]
PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def tree_identity(folder):
    return {path.relative_to(folder).as_posix():
            [hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns]
            for path in folder.rglob("*") if path.is_file()}


def execute(arguments):
    return subprocess.run(arguments, check=True, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60)


def run_scenario(workspace):
    """Run in an owned subprocess so a blocking mutation cannot hang pytest."""
    source = workspace / "Authored originals"
    source.mkdir()
    authored = workspace / "authored-test-pattern.mp4"
    execute(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1",
        "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=3", "-f", "lavfi", "-i",
        "sine=frequency=440:sample_rate=48000:duration=3", "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "ultrafast", "-threads:v", "2", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-threads:a", "2", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart", str(authored)])
    for name in ("01_completed", "02_active", "03_pending", "04_cancelled"):
        shutil.copyfile(authored, source / (name + ".mp4"))
        (source / (name + ".srt")).write_bytes(
            b"1\n00:00:00,500 --> 00:00:02,500\nAuthored regression caption\n")
    originals = tree_identity(source)
    preset = core.Preset(id="operation-contract", name="Original local destination",
                         width=180, height=320, fps=30, duration_seconds=3,
                         min_duration=1, max_duration=4)
    receipt = {"mutation_attempts": [], "cancel_callback_called": False,
               "preserved_completed_output": False, "source_preserved": False}
    project = workspace / "delivery project"
    with core.EncoderSession(project) as session:
        imported = session.import_folder(source, [preset], {
            path.name: {"captions_reviewed": True} for path in source.glob("*.mp4")})
        jobs = {job["source_name"]: job for job in imported}
        completed_id = jobs["01_completed.mp4"]["id"]
        active_id = jobs["02_active.mp4"]["id"]
        pending_id = jobs["03_pending.mp4"]["id"]
        cancelled_id = jobs["04_cancelled.mp4"]["id"]
        session.approve()
        session.cancel(cancelled_id)

        def finish_first(event):
            if event.get("job_id") == completed_id and event.get("status") == "complete":
                session.stop_after_current()

        session.run(finish_first)
        by_id = {job["id"]: job for job in session.jobs()}
        assert by_id[completed_id]["status"] == "complete", by_id[completed_id]
        completed_folder = Path(by_id[completed_id]["output"]).parent
        retained = tree_identity(completed_folder)
        stable_pending = by_id[pending_id]
        stable_cancelled = by_id[cancelled_id]

        def concurrent_choices(event):
            if receipt["cancel_callback_called"] or event.get("job_id") != active_id or event.get("status") != "running":
                return
            # This is a real, public progress callback, before the active item's
            # media is committed. No engine mutex or private status is read.
            attempts = [
                ("import", lambda: session.import_folder(source, [preset])),
                ("adjustments", lambda: session.update_job(pending_id, {"caption_offset_ms": 0})),
                ("preset", lambda: session.update_preset(pending_id, replace(preset, width=216, height=270))),
                ("approve", lambda: session.approve(pending_id)),
                ("retry", lambda: session.retry(cancelled_id)),
                ("reinspect", lambda: session.reinspect_job(pending_id)),
            ]
            for name, action in attempts:
                before = session.jobs()
                outcome = {"action": name, "rejected_with_encoder_error": False}
                try:
                    action()
                except core.EncoderError as error:
                    outcome.update(rejected_with_encoder_error=True, message=str(error))
                except Exception as error:
                    outcome.update(unexpected_error=type(error).__name__ + ": " + str(error))
                outcome["queue_unchanged"] = session.jobs() == before
                receipt["mutation_attempts"].append(outcome)
            # Cancel and stop remain usable while the queue operation owns its
            # serialization guard. A blocking global-operation lock would hang
            # this callback and the outer subprocess deadline would fail.
            session.cancel(active_id)
            session.stop_after_current()
            receipt["cancel_callback_called"] = True

        session.run(concurrent_choices)
        after = {job["id"]: job for job in session.jobs()}
        receipt["active_status_after_cancel"] = after[active_id]["status"]
        receipt["pending_plan_unchanged"] = after[pending_id] == stable_pending
        receipt["cancelled_plan_unchanged"] = after[cancelled_id] == stable_cancelled
        receipt["no_cancelled_output_committed"] = not Path(after[active_id]["output"]).exists()
        receipt["preserved_completed_output"] = tree_identity(completed_folder) == retained

        # The same actions become available once the operation has ended. Retry
        # the cancelled active row and the previously held row, then check real
        # exports independently rather than trusting status labels alone.
        for job_id in (active_id, cancelled_id):
            if next(job for job in session.jobs() if job["id"] == job_id)["status"] == "cancelled":
                session.retry(job_id)
        session.approve()
        session.run()
        receipt["actual_outputs"] = []
        for job in session.jobs():
            assert job["status"] == "complete", job
            output = Path(job["output"])
            actual = json.loads(execute(["ffprobe", "-v", "error", "-threads", "2", "-show_streams",
                "-show_frames", "-show_entries", "stream=codec_type,codec_name,width,height,sample_rate,channels:"
                "frame=media_type,width,height,best_effort_timestamp_time", "-of", "json", str(output)]).stdout)
            video = next(stream for stream in actual["streams"] if stream["codec_type"] == "video")
            audio = next(stream for stream in actual["streams"] if stream["codec_type"] == "audio")
            frames = [frame for frame in actual["frames"] if frame.get("media_type") == "video"]
            assert (video["width"], video["height"], video["codec_name"]) == (180, 320, "h264"), video
            assert (audio["codec_name"], int(audio["sample_rate"]), audio["channels"]) == ("aac", 48000, 2), audio
            assert len(frames) == 90, len(frames)
            assert {(frame["width"], frame["height"]) for frame in frames} == {(180, 320)}
            receipt["actual_outputs"].append({"job_id": job["id"], "video_frames": len(frames),
                "sha256": hashlib.sha256(output.read_bytes()).hexdigest()})
        receipt["preserved_completed_output_after_retry"] = tree_identity(completed_folder) == retained
    receipt["source_preserved"] = tree_identity(source) == originals
    return receipt


@unittest.skipUnless(PHASE >= 2 and os.name == "posix", "Concurrent queue mutation and owned POSIX group cleanup, hours 4–8")
class QueueOperationBoundaryTests(unittest.TestCase):
    def test_active_queue_rejects_mutations_but_allows_cancel_and_safe_retry(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("System FFmpeg authors and independently checks real output")
        workspace = Path(tempfile.mkdtemp(prefix="magic-encoder-operation-boundaries-"))
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        # Own a fresh process group so a timeout reaps this runner and its
        # media children without discovering or signaling unrelated processes.
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--scenario", str(workspace)],
            cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, start_new_session=True)
        try:
            stdout, stderr = process.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            stdout, stderr = process.communicate(timeout=5)
            (workspace / "scenario-stdout.txt").write_text(stdout)
            (workspace / "scenario-stderr.txt").write_text(stderr)
            self.fail(f"A queue mutation blocked the public callback. Scenario retained at {workspace}")
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)
            for stream in (process.stdout, process.stderr):
                if stream is not None and not stream.closed:
                    stream.close()
        (workspace / "scenario-stdout.txt").write_text(stdout)
        (workspace / "scenario-stderr.txt").write_text(stderr)
        receipt_path = workspace / "scenario-receipt.json"
        self.assertEqual(process.returncode, 0, f"Scenario failure retained at {workspace}: {stderr[-2000:]}")
        receipt = json.loads(receipt_path.read_text())
        for attempt in receipt["mutation_attempts"]:
            with self.subTest(action=attempt["action"]):
                self.assertTrue(attempt["rejected_with_encoder_error"], attempt)
                self.assertTrue(attempt["queue_unchanged"], attempt)
        self.assertEqual(len(receipt["mutation_attempts"]), 6)
        self.assertTrue(receipt["cancel_callback_called"])
        self.assertEqual(receipt["active_status_after_cancel"], "cancelled")
        for key in ("pending_plan_unchanged", "cancelled_plan_unchanged", "no_cancelled_output_committed",
                    "preserved_completed_output", "preserved_completed_output_after_retry", "source_preserved"):
            self.assertTrue(receipt[key], key)
        self.assertEqual(len(receipt["actual_outputs"]), 4)
        # All scenario processes have exited and its independently checked
        # outputs are reproducible test fixtures. Keep failed cases intact.
        shutil.rmtree(workspace)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--scenario":
        workspace = Path(sys.argv[2])
        receipt = run_scenario(workspace)
        (workspace / "scenario-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    else:
        unittest.main()
