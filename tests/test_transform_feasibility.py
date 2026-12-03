"""Real anamorphic inputs must expose an impossible crop before approval.

All source pictures, tones and captions are authored CC0 regression fixtures.
"""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from magic_encoder import core

PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def media(arguments):
    result = subprocess.run([str(a) for a in arguments], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=90)
    if result.returncode or result.stderr.strip():
        raise AssertionError(f"Media command failed ({result.returncode}): {arguments!r}\n"
                             + result.stderr.decode(errors="replace"))
    return result.stdout


def fingerprint(folder):
    return {p.relative_to(folder).as_posix(): (core.sha256(p), p.stat().st_mtime_ns)
            for p in folder.rglob("*") if p.is_file()}


@unittest.skipUnless(PHASE >= 2, "Transform feasibility before approval, hours 4–8")
class TransformFeasibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Independent local FFmpeg and ffprobe are required")
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-transform-feasibility-")
        cls.authored = Path(cls.workspace.name)
        cls.caption = b"1\r\n00:00:00,250 --> 00:00:01,500\r\nCC0 synthetic pattern and tone\r\n"
        for name, dimensions, sar in (("neighbor", "180x320", 1), ("extreme", "160x90", 100),
                                      ("ordinary", "160x90", 1)):
            folder = cls.authored / name
            folder.mkdir()
            path = folder / (name + ".mp4")
            media(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1",
                   "-f", "lavfi", "-i", f"testsrc2=s={dimensions}:r=30:d=2",
                   "-f", "lavfi", "-i", "sine=f=880:r=48000:d=2", "-map", "0:v:0", "-map", "1:a:0",
                   "-vf", f"setsar={sar}:max=1000", "-af", "volume=0.125", "-c:v", "libx264",
                   "-preset", "ultrafast", "-threads:v", "2", "-pix_fmt", "yuv420p",
                   "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                   "-c:a", "aac", "-threads:a", "2", "-b:a", "192000", "-ac", "2", path])
            path.with_suffix(".srt").write_bytes(cls.caption)
            probe = json.loads(media(["ffprobe", "-v", "error", "-threads", "2", "-select_streams", "v:0",
                                     "-show_frames", "-show_entries", "frame=width,height,sample_aspect_ratio",
                                     "-of", "json", path]))
            assert len(probe["frames"]) == 60
            assert {frame["sample_aspect_ratio"] for frame in probe["frames"]} == {f"{sar}:1"}
        cls.originals = fingerprint(cls.authored)

    @classmethod
    def tearDownClass(cls):
        assert fingerprint(cls.authored) == cls.originals
        cls.workspace.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="magic-encoder-transform-project-")
        self.project = Path(self.temporary.name) / "project"
        self.crop = core.Preset(id="vertical-crop", name="Vertical crop 180 by 320", width=180,
                                height=320, fps=30, duration_seconds=2, min_duration=1, max_duration=3, fit="crop")

    def tearDown(self):
        self.temporary.cleanup()

    def completed_neighbor(self, session):
        row = session.import_folder(self.authored / "neighbor", [self.crop])[0]
        self.assertTrue(row["plan"]["ready"], row["plan"])
        self.assertEqual(session.approve(row["id"]), 1)
        session.run()
        completed = session._get(row["id"])
        self.assertEqual(completed["status"], "complete", completed)
        return completed, fingerprint(Path(completed["output"]).parent)

    def assert_output(self, row):
        self.assertEqual(row["status"], "complete", row)
        path = Path(row["output"])
        probe = json.loads(media(["ffprobe", "-v", "error", "-threads", "2", "-show_streams", "-show_frames",
                                  "-show_entries", "stream:frame=media_type,width,height,sample_aspect_ratio,best_effort_timestamp_time",
                                  "-of", "json", path]))
        self.assertEqual(len(probe["streams"]), 2)
        video = next(s for s in probe["streams"] if s["codec_type"] == "video")
        audio = next(s for s in probe["streams"] if s["codec_type"] == "audio")
        self.assertEqual((video["codec_name"], video["pix_fmt"], video["width"], video["height"],
                          video["sample_aspect_ratio"]), ("h264", "yuv420p", 180, 320, "1:1"))
        self.assertEqual((audio["codec_name"], int(audio["sample_rate"]), audio["channels"]), ("aac", 48000, 2))
        frames = [f for f in probe["frames"] if f["media_type"] == "video"]
        self.assertEqual(len(frames), 60)
        self.assertEqual({(f["width"], f["height"], f["sample_aspect_ratio"]) for f in frames}, {(180, 320, "1:1")})
        timestamps = [float(f["best_effort_timestamp_time"]) for f in frames]
        self.assertAlmostEqual(timestamps[0], 0, delta=.001)
        self.assertTrue(all(abs(b - a - 1 / 30) < .00001 for a, b in zip(timestamps, timestamps[1:])))
        self.assertEqual(path.with_suffix(".srt").read_bytes(), self.caption)
        media(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1", "-xerror",
               "-err_detect", "explode", "-i", path, "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"])

    def test_real_crop_is_blocked_before_approval_and_edit_to_pad_exports_safely(self):
        with core.EncoderSession(self.project) as session:
            completed, retained = self.completed_neighbor(session)
            row = session.import_folder(self.authored / "extreme", [self.crop])[0]
            self.assertEqual(row["inspection"]["video"]["sample_aspect_ratio"], "100:1")
            self.assertFalse(row["plan"]["ready"], row["plan"])
            issue = next(i for i in row["plan"]["issues"] if i["code"] == "video_transform_unavailable")
            self.assertEqual(issue["severity"], "blocker")
            self.assertIn("Choose scale to fit and pad", issue["message"])
            self.assertEqual(row["status"], "blocked")
            self.assertEqual(session.approve(row["id"]), 0)
            session.run()
            self.assertFalse(Path(row["output"]).exists())
            self.assertEqual(session._get(row["id"])["attempt"], 0)
            fixed = session.update_preset(row["id"], dataclasses.replace(self.crop, fit="pad"))
            self.assertEqual(fixed["id"], row["id"])
            self.assertTrue(fixed["plan"]["ready"], fixed["plan"])
            self.assertFalse(fixed["approved"])
            self.assertEqual(session.approve(row["id"]), 1)
            session.run()
            self.assert_output(session._get(row["id"]))
            self.assertEqual(session._get(completed["id"]), completed)
            self.assertEqual(fingerprint(Path(completed["output"]).parent), retained)

    def test_extreme_anamorphic_pad_remains_a_valid_real_export(self):
        self.check_valid("extreme", dataclasses.replace(self.crop, fit="pad"))

    def test_normal_crop_remains_a_valid_real_export(self):
        self.check_valid("ordinary", self.crop)

    def check_valid(self, name, preset):
        with core.EncoderSession(self.project) as session:
            row = session.import_folder(self.authored / name, [preset])[0]
            self.assertTrue(row["plan"]["ready"], row["plan"])
            self.assertFalse(any(i["code"] == "video_transform_unavailable" for i in row["plan"]["issues"]))
            self.assertEqual(session.approve(row["id"]), 1)
            session.run()
            self.assert_output(session._get(row["id"]))
            self.assertTrue(session.verify_delivery()["ok"])

    def test_legacy_policy4_approved_pending_plan_cannot_survive_reopen_or_reimport(self):
        with core.EncoderSession(self.project) as session:
            completed, retained = self.completed_neighbor(session)
            # Emulate an existing version-4 cache using real current media facts.
            # The retained pre-change evidence also exercises a genuine v4 project.
            completed["inspection"]["policy_version"] = 4
            session._save(completed)
            old = session.import_folder(self.authored / "extreme", [self.crop])[0]
            old["inspection"]["policy_version"] = 4
            old["plan"]["issues"] = [i for i in old["plan"]["issues"] if i["code"] != "video_transform_unavailable"]
            old["plan"]["ready"] = True
            old.update(status="pending", approved=True)
            old["approval_fingerprint"] = session._approval_fingerprint(old)
            session._save(old)
            old_id = old["id"]
        with core.EncoderSession(self.project) as session:
            recovered = session._get(old_id)
            self.assertFalse(recovered["plan"]["ready"])
            self.assertFalse(recovered["approved"])
            self.assertEqual(recovered["status"], "blocked")
            self.assertTrue(recovered["needs_reinspection"])
            self.assertNotIn("approval_fingerprint", recovered)
            self.assertEqual(session.approve(old_id), 0)
            reimported = session.import_folder(self.authored / "extreme", [self.crop])[0]
            self.assertFalse(reimported["plan"]["ready"])
            self.assertFalse(reimported["approved"])
            self.assertIn("video_transform_unavailable", {i["code"] for i in reimported["plan"]["issues"]})
            refreshed = session.reinspect_job(old_id)
            self.assertEqual(refreshed["id"], old_id)
            self.assertEqual(refreshed["inspection"]["policy_version"], core.INSPECTION_POLICY_VERSION)
            self.assertFalse(refreshed["plan"]["ready"])
            self.assertFalse(refreshed["approved"])
            self.assertFalse(refreshed.get("needs_reinspection", False))
            self.assertIn("video_transform_unavailable", {i["code"] for i in refreshed["plan"]["issues"]})
            session.run()
            self.assertFalse(Path(refreshed["output"]).exists())
            self.assertEqual(session._get(completed["id"]), completed)
            self.assertEqual(fingerprint(Path(completed["output"]).parent), retained)
