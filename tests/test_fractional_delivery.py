"""Real fractional-rate delivery must retain a decoder-compatible timeline.

The regression was discovered with system FFmpeg 6.1.1 and shipped FFmpeg
8.0.1. Generation and independent inspection use the system tools; candidate
exports and the second inspection use LocalTools. A high MP4 timescale caused
FFmpeg 6 to lose and reorder frames despite a clean FFmpeg 8 postflight.
"""
from __future__ import annotations

from fractions import Fraction
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from magic_encoder.core import EncoderSession, LocalTools, Preset

ROOT = Path(__file__).resolve().parents[1]


def run_media(arguments):
    result = subprocess.run([str(a) for a in arguments], stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=60)
    if result.returncode or result.stderr.strip():
        raise AssertionError(f"Media command failed ({result.returncode}): {arguments!r}\n{result.stderr}")
    return result.stdout


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


class FractionalDeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("A local independent FFmpeg installation is required")
        cls.generator = shutil.which("ffmpeg")
        cls.independent_probe = shutil.which("ffprobe")
        cls.tools = LocalTools()
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-fractional-delivery-")
        cls.base = Path(cls.workspace.name)
        cls.sources = {}
        for rate in ("30", "30000/1001", "24000/1001"):
            directory = cls.base / ("source-" + rate.replace("/", "_"))
            directory.mkdir()
            path = directory / "campaign.mp4"
            duration = 120 / float(Fraction(rate))
            run_media([cls.generator, "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
                       "-f", "lavfi", "-i", f"testsrc2=size=160x90:rate={rate}:duration={duration:.12f}",
                       "-f", "lavfi", "-i", f"sine=frequency=523:sample_rate=48000:duration={duration:.12f}",
                       "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-threads:v", "2",
                       "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-frames:v", "120",
                       "-c:a", "aac", "-threads:a", "2", "-b:a", "192000", "-ar", "48000", "-ac", "2",
                       "-movflags", "+faststart", path])
            path.with_suffix(".srt").write_text("1\n00:00:00,500 --> 00:00:02,000\nAuthored synthetic fixture\n")
            cls.sources[rate] = path

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def export(self, source_rate, target_rate, resize):
        source = self.sources[source_rate]
        originals = {p: fingerprint(p) for p in (source, source.with_suffix(".srt"))}
        preset = Preset(id="fractional", name="Fractional cadence regression", fps=target_rate,
                        width=180 if resize else 160, height=320 if resize else 90,
                        duration_seconds=None, min_duration=1, max_duration=10)
        project = self.base / ("project-" + source_rate.replace("/", "_") + "-" + str(target_rate).replace("/", "_") + "-" + str(resize))
        with EncoderSession(project, tools=self.tools) as session:
            rows = session.import_folder(source.parent, [preset])
            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0]["plan"]["ready"], rows[0]["plan"])
            session.approve()
            session.run()
            job = session.jobs()[0]
            self.assertEqual(job["status"], "complete", job.get("error"))
            for path, before in originals.items():
                self.assertEqual(fingerprint(path), before, "Original bytes or modification time changed")
            return job

    def assert_decoded_timeline(self, output, rate, frames):
        expected = Fraction(str(rate))
        for probe in dict.fromkeys((self.independent_probe, self.tools.tool("ffprobe"))):
            with self.subTest(decoder=probe):
                actual = json.loads(run_media([probe, "-v", "error", "-threads", "2", "-select_streams", "v:0",
                    "-show_streams", "-show_frames", "-show_entries",
                    "stream=avg_frame_rate,time_base:frame=best_effort_timestamp_time", "-of", "json", output]))
                self.assertEqual(Fraction(actual["streams"][0]["avg_frame_rate"]), expected)
                times = [float(frame["best_effort_timestamp_time"]) for frame in actual["frames"]]
                self.assertEqual(len(times), frames, "A decoder lost delivered frames")
                self.assertAlmostEqual(times[0], 0, delta=0.000002)
                self.assertTrue(all(abs(b - a - 1 / float(expected)) < 0.000002
                                    for a, b in zip(times, times[1:])),
                                "Delivered PTS contain gaps, overlap or reordered frames")

    def test_fractional_exports_have_exact_rate_and_complete_timeline_in_both_decoders(self):
        for rate, frame_count in (("30000/1001", 120), ("24000/1001", 96), (29.97, 120)):
            with self.subTest(target_rate=rate):
                job = self.export("30", rate, resize=True)
                self.assertEqual(job["plan"]["method"], "transcode")
                self.assert_decoded_timeline(Path(job["output"]), rate, frame_count)

    def test_matching_ntsc_sources_are_preserved_byte_for_byte(self):
        for rate in ("30000/1001", "24000/1001"):
            with self.subTest(source_rate=rate):
                job = self.export(rate, rate, resize=False)
                self.assertEqual(job["plan"]["method"], "copy")
                self.assertEqual(Path(job["output"]).read_bytes(), self.sources[rate].read_bytes())
                self.assertEqual(Path(job["output"]).with_suffix(".srt").read_bytes(),
                                 self.sources[rate].with_suffix(".srt").read_bytes())
                self.assert_decoded_timeline(Path(job["output"]), rate, 120)
