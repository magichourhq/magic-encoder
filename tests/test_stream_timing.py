"""Independent real-stream placement and corruption safety regressions.

All assets are original rectangles and synthesized tones, generated into one
reused temporary workspace. The assertions inspect actual decoded timestamps;
container duration alone cannot establish delivery placement or A/V coverage.
"""
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def execute(*arguments):
    return subprocess.run(list(arguments), check=True, capture_output=True, text=True, timeout=60)


def decoded_placement(path):
    raw = json.loads(execute("ffprobe", "-v", "error", "-show_frames", "-show_streams", "-show_format",
        "-show_entries", "stream=index,codec_type,start_time,duration:format=start_time,duration:"
        "frame=media_type,best_effort_timestamp_time,pkt_duration_time,duration_time,nb_samples", "-of", "json", str(path)).stdout)
    for kind in ("video", "audio"):
        frames = [f for f in raw["frames"] if f["media_type"] == kind]
        raw[kind] = {"count": len(frames), "start": float(frames[0]["best_effort_timestamp_time"]),
                     "end": float(frames[-1]["best_effort_timestamp_time"]) + float(
                         frames[-1].get("duration_time", frames[-1].get("pkt_duration_time", 0)))}
        times = [float(f["best_effort_timestamp_time"]) for f in frames]
        raw[kind]["min_timestamp_delta"] = min(b - a for a, b in zip(times, times[1:]))
        raw[kind]["max_timestamp_delta"] = max(b - a for a, b in zip(times, times[1:]))
        if kind == "audio":
            raw[kind]["decoded_samples"] = sum(int(f.get("nb_samples", 0)) for f in frames)
            times = [float(f["best_effort_timestamp_time"]) for f in frames]
            raw[kind]["max_timestamp_delta"] = max(b - a for a, b in zip(times, times[1:]))
    del raw["frames"]
    return raw


class StreamTimingSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("System FFmpeg and ffprobe required to generate independent media")
        from magic_encoder.core import EncoderError, EncoderSession, default_presets, inspect_media
        cls.EncoderError, cls.EncoderSession, cls.inspect_media = EncoderError, EncoderSession, staticmethod(inspect_media)
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-stream-timing-")
        cls.root = Path(cls.workspace.name)
        cls.base = cls.root / "base.mp4"
        cls.preset = replace(default_presets()[0], id="timing-regression", name="Timestamp regression",
                             width=180, height=320, min_bytes=0)
        execute("ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1", "-f", "lavfi", "-i",
            "color=c=0x101827:s=180x320:r=30:d=4", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
            "-vf", "drawbox=x=40:y=80:w=100:h=120:color=0x1D6FEA:t=fill:enable='between(t,0.5,1.5)'",
            "-c:v", "libx264", "-preset", "ultrafast", "-threads:v", "2", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(cls.base))
        cls.short = cls.root / "short-audio.m4a"
        execute("ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-i", str(cls.base), "-map", "0:a:0", "-t", "1",
                "-c", "copy", str(cls.short))

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def setUp(self):
        self.case = Path(tempfile.mkdtemp(prefix=self._testMethodName + "-", dir=self.root))
        self.source = self.case / "original sources"
        self.source.mkdir()
        self.media = self.source / "timing.mp4"
        self.project = self.case / "project"

    def tearDown(self):
        shutil.rmtree(self.case)

    def generate(self, case):
        if case == "both-delayed":
            execute("ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-i", str(self.base), "-map", "0:v:0", "-map", "0:a:0",
                    "-c", "copy", "-output_ts_offset", "1", str(self.media))
        elif case == "audio-delayed":
            execute("ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-i", str(self.base), "-itsoffset", "0.5", "-i", str(self.base),
                    "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", str(self.media))
        elif case == "audio-interior-gap":
            execute("ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1", "-i", str(self.base),
                    "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-af", "aselect=\'not(between(t,1,2))\'",
                    "-c:a", "aac", "-b:a", "192k", "-threads:a", "2", str(self.media))
        elif case == "audio-short":
            execute("ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-i", str(self.base), "-i", str(self.short),
                    "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", str(self.media))
        else:
            self.fail(case)
        self.media.with_suffix(".srt").write_text("1\n00:00:00,500 --> 00:00:01,500\nBLUE\n", encoding="utf-8")
        return decoded_placement(self.media)

    def assert_import_blocks(self, case):
        observed = self.generate(case)
        if case == "both-delayed":
            self.assertAlmostEqual(observed["video"]["start"], 1.0, delta=.001)
        elif case == "audio-delayed":
            self.assertGreater(observed["audio"]["start"] - observed["video"]["start"], .45)
        elif case == "audio-interior-gap":
            self.assertGreater(observed["audio"]["end"], 3.99)
            self.assertLess(observed["audio"]["decoded_samples"] / 48000, 3.2)
            self.assertGreater(observed["audio"]["max_timestamp_delta"], 1.0)
        elif case == "audio-short":
            self.assertLess(observed["audio"]["end"], 1.1)
            self.assertAlmostEqual(observed["video"]["end"], 4.0, delta=.002)
        before = hashlib.sha256(self.media.read_bytes()).hexdigest()
        with self.EncoderSession(self.project) as session:
            session.import_folder(self.source, [self.preset])
            row = session.jobs()[0]
            self.assertFalse(row["plan"]["ready"], f"Unsupported real {case} placement was declared ready: {row['plan']}")
            self.assertEqual(row["status"], "blocked")
            self.assertTrue(any(issue["severity"] == "blocker" for issue in row["plan"]["issues"]))
            session.approve()
            session.run()
            self.assertEqual(session.jobs()[0]["status"], "blocked")
        self.assertFalse(list((self.project / "delivery").rglob("*.mp4")))
        self.assertEqual(hashlib.sha256(self.media.read_bytes()).hexdigest(), before)

    def test_phase1_common_positive_start_is_not_certified_as_unchanged(self):
        self.assert_import_blocks("both-delayed")

    def test_phase1_audio_video_offset_is_not_silently_reset_or_copied(self):
        self.assert_import_blocks("audio-delayed")

    def test_phase1_short_audio_does_not_satisfy_full_timeline_coverage(self):
        self.assert_import_blocks("audio-short")

    def test_phase1_interior_audio_gap_is_detected_despite_full_header_duration(self):
        self.assert_import_blocks("audio-interior-gap")

    def test_phase1_negative_aac_priming_preserves_video_origin_during_fps_conversion(self):
        source = self.source / "valid negative priming.mkv"
        execute("ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1", "-f", "lavfi", "-i",
            "color=c=blue:s=180x320:r=30:d=5.3", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=5.3",
            "-c:v", "libx264", "-preset", "ultrafast", "-threads:v", "2", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-b:a", "192k", "-ac", "2", "-threads:a", "2", "-avoid_negative_ts", "disabled", str(source))
        caption = b"1\n00:00:05,100 --> 00:00:05,299\nTAIL\n"
        source.with_suffix(".srt").write_bytes(caption)
        placed = decoded_placement(source)
        self.assertEqual(placed["video"]["count"], 159)
        self.assertAlmostEqual(placed["video"]["start"], 0.0, delta=.001)
        self.assertLess(placed["audio"]["start"], -.015)
        self.assertGreater(placed["audio"]["start"], -.03)
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        preset = replace(self.preset, fps=25, duration_seconds=None, min_duration=3, max_duration=6)
        with self.EncoderSession(self.project) as session:
            session.import_folder(self.source, [preset])
            job = session.jobs()[0]
            self.assertTrue(job["plan"]["ready"], job["plan"])
            self.assertEqual(job["plan"]["caption"]["preview"], [])
            session.approve(); session.run()
            final = session.jobs()[0]
            self.assertEqual(final["status"], "complete", final.get("error"))
            output = Path(final["output"])
            actual = decoded_placement(output)
            self.assertEqual(actual["video"]["count"], 133)
            self.assertAlmostEqual(actual["video"]["start"], 0.0, delta=.001)
            self.assertAlmostEqual(actual["video"]["end"], 5.32, delta=.002)
            self.assertAlmostEqual(actual["video"]["min_timestamp_delta"], 1 / 25, delta=.00001)
            self.assertAlmostEqual(actual["video"]["max_timestamp_delta"], 1 / 25, delta=.00001)
            self.assertEqual(output.with_suffix(".srt").read_bytes(), caption)
        self.assertEqual(source.with_suffix(".srt").read_bytes(), caption)
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), before)

    def test_phase1_corrupt_aac_packet_cannot_pass_compatible_copy(self):
        shutil.copyfile(self.base, self.media)
        self.media.with_suffix(".srt").write_text("1\n00:00:00,500 --> 00:00:01,500\nBLUE\n", encoding="utf-8")
        packets = json.loads(execute("ffprobe", "-v", "error", "-select_streams", "a:0", "-show_packets", "-show_entries",
            "packet=pos,size", "-of", "json", str(self.media)).stdout)["packets"]
        packet = packets[len(packets) // 2]
        offset, size = int(packet["pos"]), int(packet["size"])
        payload = bytearray(self.media.read_bytes())
        payload[offset + size // 3:offset + 2 * size // 3] = b"\xff" * (2 * size // 3 - size // 3)
        self.media.write_bytes(payload)
        # Decoder stderr is evidence even if a particular FFmpeg exits zero.
        actual = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-threads", "2", "-i", str(self.media),
            "-map", "0:a:0", "-f", "null", "-"], capture_output=True, text=True, timeout=30)
        self.assertTrue(actual.stderr.strip(), "Mutation did not establish actual AAC decode damage")
        with self.assertRaises(self.EncoderError):
            self.inspect_media(self.media)
        with self.EncoderSession(self.project) as session:
            session.import_folder(self.source, [self.preset])
            session.approve(); session.run()
            row = session.jobs()[0]
            self.assertEqual(row["status"], "blocked")
            self.assertTrue(any(i["code"] == "unreadable" for i in row["plan"]["issues"]))
        self.assertFalse(list((self.project / "delivery").rglob("*.mp4")))

    @unittest.skipUnless(PHASE >= 3, "Fresh output checking is scheduled for build phase 3")
    def test_phase3_fresh_output_checker_rejects_timeline_placement_and_coverage(self):
        for case in ("both-delayed", "audio-delayed", "audio-short", "audio-interior-gap"):
            with self.subTest(case=case):
                self.generate(case)
                normal_source = self.case / (case + "-normal")
                normal_source.mkdir()
                shutil.copyfile(self.base, normal_source / "base.mp4")
                (normal_source / "base.srt").write_text("1\n00:00:00,500 --> 00:00:01,500\nBLUE\n", encoding="utf-8")
                with self.EncoderSession(self.case / (case + "-project")) as session:
                    session.import_folder(normal_source, [self.preset])
                    job = session.jobs()[0]
                    self.assertTrue(job["plan"]["ready"], job["plan"])
                    check = session._check_output(self.media, job)
                    self.assertFalse(check["ok"], f"Fresh check certified actual {case} timing: {check}")
                self.media.unlink(); self.media.with_suffix(".srt").unlink()


if __name__ == "__main__":
    unittest.main()
