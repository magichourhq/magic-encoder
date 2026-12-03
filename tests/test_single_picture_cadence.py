"""Exact integer PTS/EOF count controls one-picture delivery preflight.

Actual exact integer PTS/EOF must determine planned output count. A rounded
decimal duration multiplied by FPS is not a safe substitute for that count.
One source picture remains valid when export creates at least two pictures.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from magic_encoder import core


def media(arguments):
    result = subprocess.run([str(arg) for arg in arguments], stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=60)
    if result.returncode or result.stderr.strip():
        raise AssertionError(f"Media failed ({result.returncode}): {arguments!r}\n{result.stderr}")
    return result.stdout


def identity(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


@unittest.skipUnless(int(os.environ.get('MAGIC_ENCODER_TEST_PHASE', '3')) >= 3, 'Measurable output cadence, hours 8–12')
class SinglePictureCadenceContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Local independent FFmpeg and ffprobe are required")
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-one-picture-")
        cls.base = Path(cls.workspace.name)
        cls.sources = {}
        for name, rate, seconds in (("one_picture", 1, 1), ("high_rate_one_second", 120, 1),
                                    ("two_pictures", 1, 2)):
            directory = cls.base / name
            directory.mkdir()
            path = directory / "campaign.mp4"
            media(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1",
                   "-f", "lavfi", "-i", f"testsrc2=size=160x90:rate={rate}:duration={seconds}",
                   "-f", "lavfi", "-i", f"sine=frequency=523:sample_rate=48000:duration={seconds}",
                   "-t", seconds, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
                   "-threads:v", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", "-threads:a", "2", "-b:a", "192000",
                   "-ar", "48000", "-ac", "2", "-movflags", "+faststart", path])
            path.with_suffix(".srt").write_bytes(b"1\r\n00:00:00,100 --> 00:00:00,500\r\nAuthored boundary fixture\r\n")
            cls.sources[name] = path

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def preset(self, fps):
        return core.Preset(id="cadence-boundary", name="Measurable output cadence", width=160, height=90,
                           fps=fps, duration_seconds=None, min_duration=0, max_duration=10)

    def assert_blocked_single_output_picture(self, source_name):
        source = self.sources[source_name]
        originals = {path: identity(path) for path in (source, source.with_suffix(".srt"))}
        with core.EncoderSession(self.base / ("blocked-" + source_name)) as session:
            row = session.import_folder(source.parent, [self.preset(1)])[0]
            self.assertFalse(row["plan"]["ready"], "A single output picture has no measurable timestamp delta")
            self.assertTrue(any(issue["severity"] == "blocker" and issue["code"] == "insufficient_output_frames"
                                for issue in row["plan"]["issues"]), row["plan"])
            self.assertEqual(session.approve(), 0)
            session.run()
            self.assertEqual(session.jobs()[0]["status"], "blocked")
            self.assertFalse(Path(session.jobs()[0]["output"]).exists())
        self.assertEqual({path: identity(path) for path in originals}, originals)

    def test_one_source_picture_to_one_output_picture_is_blocked_before_approval(self):
        self.assert_blocked_single_output_picture("one_picture")

    def test_many_source_pictures_to_one_output_picture_is_blocked_before_approval(self):
        self.assert_blocked_single_output_picture("high_rate_one_second")

    def test_one_source_picture_to_thirty_output_pictures_is_supported(self):
        source = self.sources["one_picture"]
        originals = {path: identity(path) for path in (source, source.with_suffix(".srt"))}
        with core.EncoderSession(self.base / "upsampled-one-picture") as session:
            row = session.import_folder(source.parent, [self.preset(30)])[0]
            self.assertTrue(row["plan"]["ready"], row["plan"])
            self.assertEqual(row["plan"]["method"], "transcode")
            self.assertEqual(session.approve(), 1)
            session.run()
            actual = session.jobs()[0]
            self.assertEqual(actual["status"], "complete", actual.get("error"))
            for tool in dict.fromkeys(("/usr/bin/ffprobe", session.tools.tool("ffprobe"))):
                raw = json.loads(media([tool, "-v", "error", "-threads", "2", "-select_streams", "v:0",
                                        "-show_frames", "-show_entries", "frame=best_effort_timestamp_time", "-of", "json", actual["output"]]))
                times = [float(frame["best_effort_timestamp_time"]) for frame in raw["frames"]]
                self.assertEqual(len(times), 30)
                self.assertAlmostEqual(times[0], 0, delta=.000002)
                self.assertTrue(all(abs(b - a - 1 / 30) < .000002 for a, b in zip(times, times[1:])))
            self.assertEqual(Path(actual["output"]).with_suffix(".srt").read_bytes(), source.with_suffix(".srt").read_bytes())
        self.assertEqual({path: identity(path) for path in originals}, originals)

    def test_two_second_one_fps_source_still_copies_unchanged(self):
        source = self.sources["two_pictures"]
        originals = {path: identity(path) for path in (source, source.with_suffix(".srt"))}
        with core.EncoderSession(self.base / "copy-two-pictures") as session:
            row = session.import_folder(source.parent, [self.preset(1)])[0]
            self.assertTrue(row["plan"]["ready"], row["plan"])
            self.assertEqual(row["plan"]["method"], "copy")
            self.assertEqual(session.approve(), 1)
            session.run()
            actual = session.jobs()[0]
            self.assertEqual(actual["status"], "complete", actual.get("error"))
            self.assertEqual(Path(actual["output"]).read_bytes(), source.read_bytes())
            self.assertEqual(Path(actual["output"]).with_suffix(".srt").read_bytes(), source.with_suffix(".srt").read_bytes())
        self.assertEqual({path: identity(path) for path in originals}, originals)


if __name__ == "__main__":
    unittest.main()
