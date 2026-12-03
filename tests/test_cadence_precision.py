"""Real fine-timebase jitter must not inherit Matroska's 1 ms allowance."""
from __future__ import annotations

from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from magic_encoder.core import EncoderSession, LocalTools, Preset, inspect_media

PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def run_media(arguments):
    result = subprocess.run([str(a) for a in arguments], stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=90)
    if result.returncode or result.stderr.strip():
        raise AssertionError(f"Media command failed ({result.returncode}): {arguments!r}\n{result.stderr}")
    return result.stdout


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


class CadencePrecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Independent local FFmpeg and ffprobe are required")
        cls.generator, cls.probe = shutil.which("ffmpeg"), shutil.which("ffprobe")
        cls.tools = LocalTools()
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-cadence-precision-")
        cls.base = Path(cls.workspace.name)
        cls.sources = {}
        for name, rate, jitter, suffix in (
            ("cfr-mp4", "30", False, ".mp4"),
            ("jitter-mp4", "30", True, ".mp4"),
            ("cfr-matroska", "30000/1001", False, ".mkv"),
            *(([("near-30-mp4", "29999/1000", False, ".mp4")]) if PHASE >= 3 else []),
        ):
            folder = cls.base / name
            folder.mkdir()
            path = folder / ("campaign" + suffix)
            duration = 120 / float(Fraction(rate))
            args = [cls.generator, "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
                    "-f", "lavfi", "-i", f"testsrc2=size=64x64:rate={rate}:duration={duration + 0.01:.12f}",
                    "-f", "lavfi", "-i", f"sine=frequency=523:sample_rate=48000:duration={duration:.12f}",
                    "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-threads:v", "2",
                    "-preset", "ultrafast", "-bf", "0", "-pix_fmt", "yuv420p", "-frames:v", "120",
                    "-c:a", "aac", "-threads:a", "2", "-b:a", "192000", "-ar", "48000", "-ac", "2",
                    "-fps_mode:v", "passthrough"]
            if jitter:
                args += ["-vf", r"settb=1/90000,setpts=N/(30*TB)+if(mod(N\,2)\,40\,0)",
                         "-enc_time_base:v", "1:90000"]
            if suffix == ".mp4":
                args += ["-video_track_timescale", "29999" if name == "near-30-mp4" else "90000", "-movflags", "+faststart"]
            run_media([*args, path])
            path.with_suffix(".srt").write_text("1\n00:00:00,500 --> 00:00:02,000\nOriginal synthetic cadence fixture\n")
            cls.sources[name] = path

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def decoded_grid(self, path, rate):
        raw = json.loads(run_media([self.probe, "-v", "error", "-threads", "2", "-select_streams", "v:0",
            "-show_streams", "-show_frames", "-show_entries", "stream=time_base:frame=best_effort_timestamp",
            "-of", "json", path]))
        ticks = [int(frame["best_effort_timestamp"]) for frame in raw["frames"]]
        timebase = Fraction(raw["streams"][0]["time_base"])
        step = 1 / (Fraction(str(rate)) * timebase)
        residual = [Fraction(tick - ticks[0]) - index * step for index, tick in enumerate(ticks)]
        return ticks, timebase, max(residual) - min(residual)

    def packet_hashes(self, path):
        raw = json.loads(run_media([self.probe, "-v", "error", "-threads", "2", "-select_streams", "v:0",
            "-show_packets", "-show_entries", "packet=data_hash", "-show_data_hash", "sha256", "-of", "json", path]))
        return [packet["data_hash"] for packet in raw["packets"]]

    def export(self, name, rate):
        source = self.sources[name]
        originals = {p: fingerprint(p) for p in (source, source.with_suffix(".srt"))}
        preset = Preset(id="cadence", name="Cadence precision regression", width=64, height=64, fps=rate,
                        duration_seconds=None, min_duration=1, max_duration=10)
        with EncoderSession(self.base / ("project-" + name), tools=self.tools) as session:
            jobs = session.import_folder(source.parent, [preset])
            self.assertEqual(len(jobs), 1)
            self.assertTrue(jobs[0]["plan"]["ready"], jobs[0]["plan"])
            session.approve()
            session.run()
            job = session.jobs()[0]
            self.assertEqual(job["status"], "complete", job.get("error"))
        self.assertEqual({p: fingerprint(p) for p in originals}, originals, "Original media/captions changed")
        return job

    def test_fine_timebase_jitter_is_transcoded_to_actual_30fps_grid(self):
        source = self.sources["jitter-mp4"]
        ticks, timebase, span = self.decoded_grid(source, "30")
        self.assertEqual(len(ticks), 120)
        self.assertEqual(timebase, Fraction(1, 90000))
        self.assertGreater(span, 30, "The generated fixture lost its real timestamp jitter")
        info = inspect_media(source, self.tools)
        self.assertFalse(info["video"]["constant_fps"], "Fine-timebase jitter was mistaken for CFR")
        job = self.export("jitter-mp4", "30")
        self.assertEqual(job["plan"]["method"], "transcode")
        self.assertTrue(job["plan"]["video_encode"])
        output_ticks, _, output_span = self.decoded_grid(Path(job["output"]), "30")
        # The existing declared EOF policy may hold the last picture for less
        # than one output frame, giving ceil(source duration * fps) frames.
        expected_frames = -(-Fraction(str(info["duration"])) * 30 // 1)
        self.assertEqual(len(output_ticks), int(expected_frames))
        self.assertLessEqual(output_span, 1, "Delivered timestamps are outside one quantization tick of the target grid")

    def test_exact_mp4_cfr_is_preserved_byte_for_byte(self):
        source = self.sources["cfr-mp4"]
        self.assertTrue(inspect_media(source, self.tools)["video"]["constant_fps"])
        job = self.export("cfr-mp4", "30")
        self.assertEqual(job["plan"]["method"], "copy")
        self.assertEqual(Path(job["output"]).read_bytes(), source.read_bytes())

    def test_quantized_matroska_ntsc_preserves_compatible_video(self):
        source = self.sources["cfr-matroska"]
        ticks, timebase, span = self.decoded_grid(source, "30000/1001")
        self.assertEqual(len(ticks), 120)
        self.assertEqual(timebase, Fraction(1, 1000))
        self.assertGreater(span, 0, "This control must exercise container quantization")
        self.assertLessEqual(span, 1)
        self.assertTrue(inspect_media(source, self.tools)["video"]["constant_fps"])
        job = self.export("cfr-matroska", "30000/1001")
        self.assertFalse(job["plan"]["video_encode"], "Normal Matroska quantization must retain stream-copy eligibility")
        self.assertEqual(self.packet_hashes(Path(job["output"])), self.packet_hashes(source))
        output_ticks, _, output_span = self.decoded_grid(Path(job["output"]), "30000/1001")
        self.assertEqual(len(output_ticks), 120)
        self.assertLessEqual(output_span, 1)

    @unittest.skipUnless(PHASE >= 3, "Exact target-grid output checks belong to build phase 3")
    def test_nearby_constant_rate_is_converted_to_the_exact_preset_rate(self):
        source = self.sources["near-30-mp4"]
        source_ticks, _, source_span = self.decoded_grid(source, "29999/1000")
        self.assertEqual(len(source_ticks), 120)
        self.assertEqual(source_span, 0, "This control must have exact source CFR")
        job = self.export("near-30-mp4", "30")
        self.assertTrue(job["plan"]["video_encode"], "A nearby constant rate does not satisfy an exact 30 fps preset")
        self.assertNotEqual(job["plan"]["method"], "copy")
        raw = json.loads(run_media([self.probe, "-v", "error", "-threads", "2", "-select_streams", "v:0",
            "-show_entries", "stream=avg_frame_rate", "-of", "json", job["output"]]))
        self.assertEqual(Fraction(raw["streams"][0]["avg_frame_rate"]), Fraction(30))
        _, _, output_span = self.decoded_grid(Path(job["output"]), "30")
        self.assertLessEqual(output_span, 1, "The entire delivered timeline must fit the actual requested cadence")
