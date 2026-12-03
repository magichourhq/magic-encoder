"""Real-media checks for editing and repairing an existing delivery queue.

These regressions are prepared for hours 4–8 of the timed build. The default
suite runs them; MAGIC_ENCODER_TEST_PHASE=1 explicitly skips the entire class.
System FFmpeg generates original test patterns and ffprobe independently
decodes each result. No mock encoder can satisfy the output assertions.
"""
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest

from magic_encoder import core

PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def execute(*arguments):
    return subprocess.run(list(arguments), check=True, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60)


def file_identity(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def tree_identity(folder):
    return {path.relative_to(folder).as_posix(): file_identity(path)
            for path in folder.rglob("*") if path.is_file()}


@unittest.skipUnless(PHASE >= 2, "Queued preset editing and reinspection, hours 4–8")
class QueueReplanningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("System FFmpeg and ffprobe are required for independent real-media checks")
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-queue-replanning-")
        cls.root = Path(cls.workspace.name)
        cls.base = cls.root / "authored-test-pattern.mp4"
        cls.repaired = cls.root / "replacement-authored-test-pattern.mp4"
        for path, size in ((cls.base, "160x90"), (cls.repaired, "192x108")):
            execute("ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
                    "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30:duration=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                    "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
                    "-threads:v", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                    "-threads:a", "2", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(path))
        cls.caption = b"1\n00:00:00,250 --> 00:00:01,500\nOriginal authored caption\n"
        cls.replacement_caption = b"1\n00:00:00,500 --> 00:00:01,750\nRepaired authored caption\n"
        cls.preset = core.Preset(id="replanning-delivery", name="Original delivery requirements",
                                 width=180, height=320, fps=30, duration_seconds=2,
                                 min_duration=1, max_duration=3)
        cls.edited = replace(cls.preset, name="Reviewed feed requirements", width=216,
                             height=270, fps=25, fit="crop")

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def setUp(self):
        self.case = Path(tempfile.mkdtemp(prefix=self._testMethodName + "-", dir=self.root))
        self.source = self.case / "Authored originals Ω"
        self.source.mkdir()
        self.project = self.case / "Local delivery project"

    def tearDown(self):
        shutil.rmtree(self.case)

    def add_source(self, name, *, damaged=False, caption=None):
        path = self.source / (name + ".mp4")
        if damaged:
            path.write_bytes(b"This authored fixture deliberately has no readable media container.\n")
        else:
            shutil.copyfile(self.base, path)
        path.with_suffix(".srt").write_bytes(self.caption if caption is None else caption)
        return path

    def import_sources(self, session):
        choices = {path.name: {"captions_reviewed": True, "caption_offset_ms": 0}
                   for path in self.source.glob("*.mp4")}
        return session.import_folder(self.source, [self.preset], choices)

    @staticmethod
    def job(session, job_id):
        return next(row for row in session.jobs() if row["id"] == job_id)

    def finish_only_first(self, session):
        first_id = session.jobs()[0]["id"]
        session.approve()

        def stop_after_success(event):
            if event.get("job_id") == first_id and event.get("status") == "complete":
                session.stop_after_current()

        session.run(stop_after_success)
        completed = self.job(session, first_id)
        self.assertEqual(completed["status"], "complete", completed.get("error"))
        self.assertEqual([row["status"] for row in session.jobs()], ["complete", "pending"])
        return completed, tree_identity(Path(completed["output"]).parent)

    def assert_preserved(self, completed, identity):
        self.assertEqual(tree_identity(Path(completed["output"]).parent), identity,
                         "An earlier successful output, caption or receipt was rewritten")

    def assert_actual_output(self, job, preset, expected_caption):
        self.assertEqual(job["status"], "complete", job.get("error"))
        path = Path(job["output"])
        actual = json.loads(execute("ffprobe", "-v", "error", "-threads", "2", "-show_streams",
            "-show_frames", "-show_entries", "stream:frame=media_type,width,height,pix_fmt,"
            "sample_aspect_ratio,interlaced_frame,best_effort_timestamp_time", "-of", "json", str(path)).stdout)
        videos = [stream for stream in actual["streams"] if stream["codec_type"] == "video"]
        audios = [stream for stream in actual["streams"] if stream["codec_type"] == "audio"]
        self.assertEqual((len(actual["streams"]), len(videos), len(audios)), (2, 1, 1))
        self.assertEqual((videos[0]["width"], videos[0]["height"], videos[0]["codec_name"], videos[0]["pix_fmt"]),
                         (preset.width, preset.height, "h264", "yuv420p"))
        self.assertEqual(videos[0].get("sample_aspect_ratio"), "1:1")
        self.assertTrue(all(float(side.get("rotation", 0)) == 0
                            for side in videos[0].get("side_data_list", [])))
        self.assertEqual((audios[0]["codec_name"], int(audios[0]["sample_rate"]), audios[0]["channels"]),
                         ("aac", preset.sample_rate, preset.channels))
        frames = [frame for frame in actual["frames"] if frame.get("media_type") == "video"]
        self.assertEqual(len(frames), round(2 * preset.fps))
        self.assertEqual({(frame["width"], frame["height"], frame["pix_fmt"]) for frame in frames},
                         {(preset.width, preset.height, "yuv420p")})
        self.assertEqual({frame["sample_aspect_ratio"] for frame in frames}, {"1:1"})
        self.assertFalse(any(frame.get("interlaced_frame") for frame in frames))
        times = [float(frame["best_effort_timestamp_time"]) for frame in frames]
        self.assertAlmostEqual(times[0], 0, delta=.001)
        self.assertTrue(all(abs(b - a - 1 / preset.fps) < .00001 for a, b in zip(times, times[1:])),
                        "Edited requirements were not reflected in decoded output cadence")
        self.assertAlmostEqual(times[-1] + 1 / preset.fps, 2, delta=.002)
        self.assertEqual(path.with_suffix(".srt").read_bytes(), expected_caption)

    def assert_waits_for_approval(self, session, job_id):
        before = self.job(session, job_id)
        self.assertFalse(before["approved"], "The edited or reinspected plan retained approval")
        session.run()
        after = self.job(session, job_id)
        self.assertNotEqual(after["status"], "complete")
        self.assertFalse(Path(after["output"]).exists(), "A changed plan exported before approval")

    def test_editing_approved_pending_item_after_success_changes_actual_output_only_after_new_approval(self):
        self.add_source("01_completed")
        self.add_source("02_edit_this")
        originals = tree_identity(self.source)
        with core.EncoderSession(self.project) as session:
            imported = self.import_sources(session)
            completed, retained = self.finish_only_first(session)
            job_id = imported[1]["id"]
            self.assertTrue(self.job(session, job_id)["approved"])
            updated = session.update_preset(job_id, self.edited)
            self.assertEqual((updated["id"], updated["target"], updated["preset"]),
                             (job_id, self.preset.id, self.edited.to_dict()))
            self.assertEqual(len(session.jobs()), 2)
            self.assertEqual(updated["plan"]["output_geometry"], [216, 270])
            self.assertEqual(updated["plan"]["output_fps"], 25)
            self.assert_waits_for_approval(session, job_id)
            self.assert_preserved(completed, retained)
            self.assertEqual(session.approve(job_id), 1)
            session.run()
            self.assert_actual_output(self.job(session, job_id), self.edited, self.caption)
            self.assert_actual_output(self.job(session, completed["id"]), self.preset, self.caption)
            self.assert_preserved(completed, retained)
        self.assertEqual(tree_identity(self.source), originals)

    def test_complete_preset_and_inspection_remain_immutable(self):
        self.add_source("completed")
        originals = tree_identity(self.source)
        with core.EncoderSession(self.project) as session:
            self.import_sources(session)
            session.approve(); session.run()
            completed = session.jobs()[0]
            self.assert_actual_output(completed, self.preset, self.caption)
            retained = tree_identity(Path(completed["output"]).parent)
            with self.assertRaises(core.EncoderError):
                session.update_preset(completed["id"], self.edited)
            with self.assertRaises(core.EncoderError):
                session.reinspect_job(completed["id"])
            self.assertEqual(session.jobs()[0], completed)
            self.assert_preserved(completed, retained)
        self.assertEqual(tree_identity(self.source), originals)

    def test_preset_edit_refuses_changing_destination_identity_without_mutating_the_row(self):
        self.add_source("pending")
        with core.EncoderSession(self.project) as session:
            original = self.import_sources(session)[0]
            session.approve(original["id"])
            approved = session.jobs()[0]
            with self.assertRaises(core.EncoderError):
                session.update_preset(original["id"], replace(self.edited, id="different-destination"))
            self.assertEqual(session.jobs(), [approved])
            self.assertFalse(Path(approved["output"]).exists())

    def test_reinspection_repairs_broken_media_and_sidecar_in_same_row_and_records_previous_hash(self):
        self.add_source("01_completed")
        broken = self.add_source("02_repair_this", damaged=True, caption=b"Not a valid caption\n")
        before_repair = tree_identity(self.source)
        with core.EncoderSession(self.project) as session:
            imported = self.import_sources(session)
            by_name = {row["source_name"]: row for row in imported}
            bad = by_name[broken.name]
            self.assertEqual(bad["status"], "blocked")
            session.approve(); session.run()
            completed = self.job(session, by_name["01_completed.mp4"]["id"])
            retained = tree_identity(Path(completed["output"]).parent)
            self.assertEqual(tree_identity(self.source), before_repair)
            old_hash = bad["inspection"]["sha256"]
            shutil.copyfile(self.repaired, broken)
            broken.with_suffix(".srt").write_bytes(self.replacement_caption)
            repaired_originals = tree_identity(self.source)
            events = []
            updated = session.reinspect_job(bad["id"], on_event=events.append)
            self.assertEqual(len(session.jobs()), 2)
            self.assertEqual((updated["id"], updated["preset"], updated["adjustments"]),
                             (bad["id"], bad["preset"], bad["adjustments"]))
            self.assertEqual(updated["inspection"]["sha256"], file_identity(broken)[0])
            self.assertNotEqual(updated["inspection"]["sha256"], old_hash)
            self.assertEqual((updated["inspection"]["video"]["width"], updated["inspection"]["video"]["height"]),
                             (192, 108))
            self.assertEqual(updated["plan"]["caption"]["source_sha256"],
                             file_identity(broken.with_suffix(".srt"))[0])
            self.assertTrue(updated["plan"]["ready"], updated["plan"])
            with sqlite3.connect(session.database) as database:
                details = [row[0] for row in database.execute("SELECT detail FROM events WHERE job_id=?", (bad["id"],))]
            self.assertTrue(any(old_hash in detail for detail in details),
                            "Reinspection lost the previous source hash from the local event history")
            self.assert_waits_for_approval(session, bad["id"])
            session.approve(bad["id"]); session.run()
            self.assert_actual_output(self.job(session, bad["id"]), self.preset, self.replacement_caption)
            self.assertEqual([row["status"] for row in session.jobs()], ["complete", "complete"])
            self.assert_preserved(completed, retained)
            self.assertEqual(tree_identity(self.source), repaired_originals)

    def test_reinspection_recovers_a_real_stale_source_failure_without_adding_obsolete_duplicate(self):
        self.add_source("01_completed")
        changed = self.add_source("02_replace_this")
        with core.EncoderSession(self.project) as session:
            imported = self.import_sources(session)
            completed, retained = self.finish_only_first(session)
            bad = imported[1]
            shutil.copyfile(self.repaired, changed)
            changed.with_suffix(".srt").write_bytes(self.replacement_caption)
            repaired_originals = tree_identity(self.source)
            session.run()
            self.assertEqual(self.job(session, bad["id"])["status"], "failed")
            self.assertFalse(Path(bad["output"]).exists())
            updated = session.reinspect_job(bad["id"])
            self.assertEqual((updated["id"], len(session.jobs())), (bad["id"], 2))
            self.assertNotEqual(updated["inspection"]["sha256"], bad["inspection"]["sha256"])
            self.assertIsNone(updated.get("error"))
            self.assert_waits_for_approval(session, bad["id"])
            session.approve(bad["id"]); session.run()
            self.assert_actual_output(self.job(session, bad["id"]), self.preset, self.replacement_caption)
            self.assert_preserved(completed, retained)
            self.assertEqual(tree_identity(self.source), repaired_originals)

    def test_reinspection_rediscovers_new_sidecar_after_missing_caption_was_repaired(self):
        media = self.add_source("caption_repaired")
        media.with_suffix(".srt").unlink()
        with core.EncoderSession(self.project) as session:
            original = self.import_sources(session)[0]
            self.assertEqual(original["status"], "blocked")
            self.assertIsNone(original["caption_path"])
            media.with_suffix(".SRT").write_bytes(self.replacement_caption)
            repaired_originals = tree_identity(self.source)
            updated = session.reinspect_job(original["id"])
            self.assertEqual(len(session.jobs()), 1)
            self.assertEqual(Path(updated["caption_path"]), media.with_suffix(".SRT"))
            self.assertTrue(updated["plan"]["ready"], updated["plan"])
            self.assert_waits_for_approval(session, original["id"])
            session.approve(original["id"]); session.run()
            self.assert_actual_output(session.jobs()[0], self.preset, self.replacement_caption)
            self.assertEqual(tree_identity(self.source), repaired_originals)

    def test_preset_edit_after_failed_existing_destination_preserves_prior_bytes_and_uses_fresh_path(self):
        self.add_source("retry_with_edited_requirements")
        originals = tree_identity(self.source)
        with core.EncoderSession(self.project) as session:
            original = self.import_sources(session)[0]
            occupied = Path(original["output"])
            occupied.parent.mkdir(parents=True)
            shutil.copyfile(self.base, occupied)
            occupied.with_suffix(".srt").write_bytes(self.caption)
            (occupied.parent / "keep-local-note.txt").write_bytes(b"Preserve this prior local output and note.\n")
            retained = tree_identity(occupied.parent)
            session.approve(original["id"]); session.run()
            self.assertEqual(session.jobs()[0]["status"], "failed")
            self.assertEqual(tree_identity(occupied.parent), retained)
            updated = session.update_preset(original["id"], self.edited)
            self.assertEqual((updated["id"], len(session.jobs())), (original["id"], 1))
            self.assertNotEqual(Path(updated["output"]).parent, occupied.parent)
            self.assert_waits_for_approval(session, original["id"])
            session.approve(original["id"]); session.run()
            self.assert_actual_output(session.jobs()[0], self.edited, self.caption)
            self.assertEqual(tree_identity(occupied.parent), retained)
        self.assertEqual(tree_identity(self.source), originals)

    def test_saved_legacy_inspection_needs_fresh_inspection_and_approval_while_success_stays_intact(self):
        self.add_source("01_completed")
        self.add_source("02_legacy_pending")
        originals = tree_identity(self.source)
        with core.EncoderSession(self.project) as session:
            imported = self.import_sources(session)
            completed, retained = self.finish_only_first(session)
            pending_id = imported[1]["id"]
            database_path = session.database
        # Represent an actual older saved queue: no policy marker and none of
        # the later decoded SAR facts. The old approval remains in SQLite.
        with sqlite3.connect(database_path) as database:
            payload = json.loads(database.execute("SELECT payload FROM jobs WHERE id=?", (pending_id,)).fetchone()[0])
            payload["inspection"].pop("policy_version", None)
            payload["inspection"]["video"].pop("decoded_sample_aspect_ratios", None)
            database.execute("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(payload), pending_id))
        with core.EncoderSession(self.project) as session:
            stale = self.job(session, pending_id)
            self.assertFalse(stale.get("approved"), "An older inspection retained export approval on reopen")
            # Editing requirements cannot certify missing inspection facts.
            try:
                session.update_preset(pending_id, self.edited)
            except core.EncoderError:
                pass
            try:
                session.approve(pending_id)
                session.run()
            except core.EncoderError:
                pass
            self.assertNotEqual(self.job(session, pending_id)["status"], "complete")
            self.assertFalse(Path(self.job(session, pending_id)["output"]).exists())
            self.assert_preserved(completed, retained)
            updated = session.reinspect_job(pending_id)
            self.assertEqual(updated["inspection"]["policy_version"], core.INSPECTION_POLICY_VERSION)
            self.assertTrue(updated["inspection"]["video"]["decoded_sample_aspect_ratios"])
            self.assertEqual(len(session.jobs()), 2)
            self.assert_waits_for_approval(session, pending_id)
            session.approve(pending_id); session.run()
            final = self.job(session, pending_id)
            self.assert_actual_output(final, core.Preset.from_dict(final["preset"]), self.caption)
            self.assert_preserved(completed, retained)
            self.assertEqual(self.job(session, completed["id"])["status"], "complete")
        self.assertEqual(tree_identity(self.source), originals)


if __name__ == "__main__":
    unittest.main()
