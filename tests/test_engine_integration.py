"""Real FFmpeg regression tests, deliberately independent of engine observations.

Run the completed suite with:
    python3 -m unittest discover -s tests -v

During the timed build only, MAGIC_ENCODER_TEST_PHASE=1 or 2 selects the
features scheduled for that phase. The final/default suite runs all phases.
"""
from __future__ import annotations

from dataclasses import replace
import array
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def fingerprint(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fresh_probe(path: Path) -> dict:
    result = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-show_frames",
                             "-show_entries", "stream:format:frame=media_type,width,height,best_effort_timestamp_time",
                             "-of", "json", str(path)], check=True, capture_output=True, text=True, timeout=60)
    return json.loads(result.stdout)


def active_encoder_for(project: Path) -> list[int]:
    """Linux-only real-process evidence, not the engine's status strings."""
    found = []
    for directory in Path("/proc").iterdir():
        if not directory.name.isdigit():
            continue
        try:
            args = (directory / "cmdline").read_bytes().split(b"\0")
            if args and b"ffmpeg" in Path(os.fsdecode(args[0])).name.encode() and any(
                    option in args for option in (b"-c:v", b"-codec:v", b"-vcodec")):
                if any(os.fsencode(project) in arg for arg in args):
                    found.append(int(directory.name))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            pass
    return found


class RealEngineIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Local FFmpeg and ffprobe are required for real media regression tests")
        from magic_encoder.core import EncoderError, EncoderSession, Preset, default_presets
        cls.EncoderError, cls.EncoderSession, cls.Preset = EncoderError, EncoderSession, Preset
        cls.defaults = {preset.id: preset for preset in default_presets()}
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-regression-")
        cls.root = Path(cls.workspace.name)
        cls.synthetic = cls.root / "originals" / "campaign"
        subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_fixtures.py"), "--small",
                        "--output", str(cls.synthetic)], check=True, capture_output=True, text=True, timeout=180)
        cls.adjustments = json.loads((cls.synthetic.parent / "approved-adjustments.json").read_text())
        cls.small_reels = replace(cls.defaults["reels"], id="test-reels", name="Regression portrait",
                                  width=180, height=320)
        cls.small_linkedin = replace(cls.defaults["linkedin"], id="test-linkedin", name="Regression feed",
                                     width=216, height=270)

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def setUp(self):
        self.case = Path(tempfile.mkdtemp(prefix=self._testMethodName + "-", dir=self.root))
        self.source = self.case / "Source files with spaces Ω"
        self.source.mkdir()
        self.project = self.case / "delivery project Ω"
        self.sessions = []

    def tearDown(self):
        for session in reversed(self.sessions):
            session.close()
        shutil.rmtree(self.case)

    def session(self):
        result = self.EncoderSession(self.project)
        self.sessions.append(result)
        return result

    def copy_sources(self, *fixture_ids: str, full: bool = False) -> dict:
        base = ROOT / "fixtures" / "campaign" if full else self.synthetic
        result = {}
        for fixture_id in fixture_ids:
            for extension in (".mp4", ".srt"):
                source = base / (fixture_id + extension)
                shutil.copyfile(source, self.source / source.name)
            result[fixture_id + ".mp4"] = self.adjustments[fixture_id + ".mp4"]
        return result

    def source_hashes(self):
        return {str(path.relative_to(self.source)): fingerprint(path) for path in self.source.rglob("*") if path.is_file()}

    def output_for(self, job: dict) -> Path:
        candidate = Path(job["output"])
        if candidate.is_absolute():
            return candidate
        for root in (self.project, self.project / "delivery"):
            if (root / candidate).is_file():
                return root / candidate
        self.fail(f"No retained output for job {job['id']}: {candidate}")

    def assert_complete(self, session):
        jobs = session.jobs()
        self.assertTrue(jobs, "No jobs were queued")
        self.assertEqual({row["status"] for row in jobs}, {"complete"}, json.dumps(jobs, default=str)[:6000])
        return jobs

    def assert_media(self, path: Path, width: int, height: int, fps: int):
        probe = fresh_probe(path)
        video = [stream for stream in probe["streams"] if stream["codec_type"] == "video"]
        audio = [stream for stream in probe["streams"] if stream["codec_type"] == "audio"]
        self.assertEqual(len(probe["streams"]), 2)
        self.assertEqual(len(video), 1)
        self.assertEqual(len(audio), 1)
        self.assertEqual((video[0]["width"], video[0]["height"], video[0]["codec_name"], video[0]["pix_fmt"]),
                         (width, height, "h264", "yuv420p"))
        self.assertEqual(video[0].get("sample_aspect_ratio", "1:1"), "1:1")
        self.assertEqual(video[0].get("field_order", "progressive"), "progressive")
        self.assertEqual((audio[0]["codec_name"], int(audio[0]["sample_rate"]), audio[0]["channels"]), ("aac", 48000, 2))
        self.assertTrue(all(float(side.get("rotation", 0)) == 0 for side in video[0].get("side_data_list", [])))
        frames = [frame for frame in probe["frames"] if frame.get("media_type") == "video"]
        self.assertEqual({(frame["width"], frame["height"]) for frame in frames}, {(width, height)})
        times = [float(frame["best_effort_timestamp_time"]) for frame in frames]
        self.assertEqual(len(times), 4 * fps)
        self.assertTrue(all(abs((b - a) - 1 / fps) < .001 for a, b in zip(times, times[1:])))
        self.assertAlmostEqual(float(probe["format"]["duration"]), 4.0, delta=1 / fps + .005)
        result = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-i", str(path),
                                 "-map", "0:a:0", "-ac", "2", "-ar", "48000", "-f", "f32le", "pipe:1"],
                                check=True, capture_output=True, timeout=60)
        samples = array.array("f")
        samples.frombytes(result.stdout)
        if sys.byteorder != "little":
            samples.byteswap()
        peak = max(abs(value) for value in samples)
        self.assertLessEqual(20 * math.log10(peak), -.9, "Exported audio exceeds the pinned sample-peak ceiling")
        self.assertGreater(math.sqrt(sum(value * value for value in samples) / len(samples)), .05,
                           "The output muted or nearly muted the fixture audio")

    def assert_actual_panel_events(self, job, output):
        video, preset = job["inspection"]["video"], job["preset"]
        dar = video["width"] * float(Fraction(video["sample_aspect_ratio"].replace(":", "/"))) / video["height"]
        width, height = preset["width"], preset["height"]
        content_height = height if dar < width / height else max(2, int(width / dar) // 2 * 2)
        x, y = width // 2, round((height - content_height) / 2 + .76 * content_height)
        for at, name, expected in ((.75, "BLUE", (29, 111, 234)), (2.5, "GREEN", (22, 165, 106)),
                                   (3.8, "AMBER", (235, 172, 22))):
            result = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
                                     "-ss", str(at), "-i", str(output), "-frames:v", "1", "-pix_fmt", "rgb24",
                                     "-f", "rawvideo", "pipe:1"], check=True, capture_output=True, timeout=30)
            offset = (y * width + x) * 3
            observed = result.stdout[offset:offset + 3]
            self.assertEqual(len(result.stdout), width * height * 3)
            self.assertLessEqual(max(abs(a - b) for a, b in zip(observed, expected)), 25,
                                 f"Actual output does not show {name} at its authored event time {at}s")

    def encoded_packet_hashes(self, path, stream):
        result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", str(stream), "-show_packets",
                                 "-show_data_hash", "sha256", "-show_entries", "packet=data_hash", "-of", "json", str(path)],
                                check=True, capture_output=True, text=True, timeout=30)
        return [packet["data_hash"] for packet in json.loads(result.stdout)["packets"]]

    def test_phase1_editable_preset_real_batch_and_immutable_originals(self):
        adjustments = self.copy_sources("01_wrong_dimensions", "06_unchanged")
        before = self.source_hashes()
        preset = self.Preset.from_dict(self.small_reels.to_dict())
        session = self.session()
        session.import_folder(self.source, [preset], adjustments)
        session.approve()
        session.run()
        jobs = self.assert_complete(session)
        self.assertEqual(len(jobs), 2)
        for job in jobs:
            output = self.output_for(job)
            self.assert_media(output, 180, 320, 30)
            self.assertTrue(output.with_suffix(".srt").is_file())
            if job["source_name"] == "06_unchanged.mp4":
                self.assertEqual(fingerprint(output), before["06_unchanged.mp4"], "Compatible file was unnecessarily rewritten")
        self.assertEqual(self.source_hashes(), before, "Original media or captions were changed")

    def test_phase1_invalid_preset_and_nested_destination_are_rejected(self):
        with self.assertRaises((self.EncoderError, ValueError)):
            self.Preset.from_dict({**self.small_reels.to_dict(), "width": 0})
        self.copy_sources("06_unchanged")
        session = self.EncoderSession(self.source / "nested delivery")
        self.sessions.append(session)
        with self.assertRaises((self.EncoderError, ValueError)):
            session.import_folder(self.source, [self.small_reels], self.adjustments)

    def test_phase1_spaces_unicode_and_shell_metacharacters_are_literal_paths(self):
        name = "-- campaign [Ω] ; touch MAGIC_ENCODER_SHELL_BUG ; #"
        media = self.source / (name + ".mp4")
        shutil.copyfile(self.synthetic / "01_wrong_dimensions.mp4", media)
        shutil.copyfile(self.synthetic / "01_wrong_dimensions.srt", media.with_suffix(".srt"))
        source_hash = fingerprint(media)
        session = self.session()
        session.import_folder(self.source, [self.small_reels], {media.name: self.adjustments["01_wrong_dimensions.mp4"]})
        session.approve()
        session.run()
        job = self.assert_complete(session)[0]
        self.assert_media(self.output_for(job), 180, 320, 30)
        self.assertEqual(fingerprint(media), source_hash)
        self.assertFalse((ROOT / "MAGIC_ENCODER_SHELL_BUG").exists())
        self.assertFalse((self.case / "MAGIC_ENCODER_SHELL_BUG").exists())

    def test_phase1_symlink_inputs_are_ignored(self):
        (self.source / "outside.mp4").symlink_to(self.synthetic / "06_unchanged.mp4")
        (self.source / "outside.srt").symlink_to(self.synthetic / "06_unchanged.srt")
        session = self.session()
        try:
            imported = session.import_folder(self.source, [self.small_reels])
        except self.EncoderError as error:
            self.assertIn("No supported", str(error))
        else:
            self.assertEqual(imported, [])
        self.assertEqual(session.jobs(), [])

    def test_phase1_corrupted_packet_cannot_pass_as_compatible_unchanged_media(self):
        from magic_encoder.core import inspect_media
        source = ROOT / "fixtures" / "campaign" / "06_unchanged.mp4"
        result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_packets",
                                 "-show_entries", "packet=pos,size,flags", "-of", "json", str(source)],
                                check=True, capture_output=True, text=True, timeout=30)
        first = json.loads(result.stdout)["packets"][0]
        data = bytearray(source.read_bytes())
        start = int(first["pos"]) + int(first["size"]) // 2
        data[start:start + 100] = b"\xff" * 100
        damaged = self.source / "damaged_but_same_geometry.mp4"
        damaged.write_bytes(data)
        shutil.copyfile(source.with_suffix(".srt"), damaged.with_suffix(".srt"))
        # This system FFmpeg has demonstrated exit 0 despite error diagnostics.
        # Establish corruption from actual decoding, not from our filename or a
        # guessed header change, then require the application to reject it.
        decode = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-threads", "2",
                                 "-i", str(damaged), "-map", "0:v:0", "-f", "null", "-"],
                                capture_output=True, timeout=60)
        self.assertTrue(decode.stderr.strip(), "The mutation did not exercise a real decoder error")
        with self.assertRaises(self.EncoderError):
            inspect_media(damaged)
        session = self.session()
        session.import_folder(self.source, [self.defaults["reels"]],
                              {damaged.name: self.adjustments["06_unchanged.mp4"]})
        session.approve()
        session.run()
        self.assertEqual({row["status"] for row in session.jobs()}, {"blocked"})
        self.assertFalse(list((self.project / "delivery").rglob("*.mp4")))

    def test_phase1_fps_rounding_preserves_valid_end_caption_and_original_srt_bytes(self):
        media = self.source / "83_frames_at_15fps.mp4"
        duration = 83 / 15
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-filter_threads", "1", "-f", "lavfi", "-i",
                        f"color=c=blue:s=180x320:r=15:d={duration:.10f}", "-f", "lavfi", "-i",
                        f"sine=frequency=440:sample_rate=48000:duration={duration:.10f}",
                        "-map", "0:v:0", "-map", "1:a:0", "-frames:v", "83", "-c:v", "libx264", "-threads:v", "2",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-threads:a", "2", "-ac", "2", str(media)],
                       check=True, capture_output=True, timeout=60)
        sidecar = media.with_suffix(".srt")
        sidecar.write_bytes(b"1\n00:00:05,100 --> 00:00:05,533\nBLUE TAIL\n")
        source_hashes = self.source_hashes()
        original_srt = sidecar.read_bytes()
        preset = replace(self.small_reels, fps=25, duration_seconds=None, min_duration=2.5, max_duration=7)
        adjustments = {media.name: {"caption_anchors": [{"start": 5.1, "end": 5.533, "text": "BLUE TAIL"}],
                                   "caption_reference": "Authored synthetic full-blue clip ending at83/15seconds"}}
        session = self.session()
        job = session.import_folder(self.source, [preset], adjustments)[0]
        self.assertFalse(job["plan"]["caption"]["preview"], "An already valid cue should not need trimming")
        self.assertTrue(any("hold" in fix.lower() for fix in job["plan"]["fixes"]),
                        "The fix preview omitted the bounded final-frame hold used by FPS conversion")
        session.approve()
        session.run()
        output = self.output_for(self.assert_complete(session)[0])
        probe = fresh_probe(output)
        frames = [frame for frame in probe["frames"] if frame.get("media_type") == "video"]
        times = [float(frame["best_effort_timestamp_time"]) for frame in frames]
        self.assertEqual(len(frames), 139, "15→25fps lost the final source interval")
        self.assertTrue(all(abs(b - a - 1 / 25) < .001 for a, b in zip(times, times[1:])))
        actual_end = times[-1] + 1 / 25
        self.assertGreaterEqual(actual_end, 5.533)
        self.assertLessEqual(actual_end, duration + 1 / 25 + .002)
        self.assertEqual(output.with_suffix(".srt").read_bytes(), original_srt,
                         "Frame-rate conversion silently rewrote a valid source caption")
        self.assertEqual(self.source_hashes(), source_hashes)

    @unittest.skipUnless(PHASE >= 2, "Scheduled for hours 4–8")
    def test_phase2_bad_captions_block_then_explicit_adjustments_repair(self):
        self.copy_sources("05_caption_drift")
        session = self.session()
        jobs = session.import_folder(self.source, [self.small_reels])
        self.assertEqual(len(jobs), 1)
        session.approve()
        session.run()
        self.assertEqual(session.jobs()[0]["status"], "blocked")
        session.update_job(jobs[0]["id"], self.adjustments["05_caption_drift.mp4"])
        session.approve(jobs[0]["id"])
        session.run()
        output = self.output_for(self.assert_complete(session)[0])
        captions = output.with_suffix(".srt").read_text(encoding="utf-8")
        self.assertIn("00:00:00,500 --> 00:00:01,500", captions)
        self.assertIn("00:00:02,000 --> 00:00:03,000", captions)
        self.assertIn("00:00:03,600 --> 00:00:04,000", captions)
        self.assertNotIn("00:00:04,800", captions)

    @unittest.skipUnless(PHASE >= 2, "Scheduled for hours 4–8")
    def test_phase2_modified_source_is_never_exported_from_stale_approval(self):
        adjustments = self.copy_sources("06_unchanged")
        session = self.session()
        session.import_folder(self.source, [self.small_reels], adjustments)
        session.approve()
        path = self.source / "06_unchanged.mp4"
        path.write_bytes(path.read_bytes() + b"SOURCE MUTATED AFTER APPROVAL")
        try:
            session.run()
        except self.EncoderError:
            pass
        self.assertNotIn("complete", {row["status"] for row in session.jobs()})
        self.assertFalse(list((self.project / "delivery").rglob("*.mp4")))

    @unittest.skipUnless(PHASE >= 2, "Scheduled for hours 4–8")
    def test_phase2_modified_caption_sidecar_invalidates_saved_approval(self):
        adjustments = self.copy_sources("06_unchanged")
        session = self.session()
        session.import_folder(self.source, [self.small_reels], adjustments)
        session.approve()
        sidecar = self.source / "06_unchanged.srt"
        sidecar.write_text(sidecar.read_text().replace("GREEN PANEL", "UNAPPROVED WORDS"))
        try:
            session.run()
        except self.EncoderError:
            pass
        self.assertNotIn("complete", {row["status"] for row in session.jobs()})
        self.assertFalse(list((self.project / "delivery").rglob("*.mp4")))

    @unittest.skipUnless(PHASE >= 2, "Scheduled for hours 4–8")
    def test_phase2_known_copy_size_violation_is_visible_before_export(self):
        adjustments = self.copy_sources("06_unchanged")
        media = self.source / "06_unchanged.mp4"
        limited = replace(self.small_reels, max_bytes=media.stat().st_size - 1000)
        session = self.session()
        job = session.import_folder(self.source, [limited], adjustments)[0]
        self.assertFalse(job["plan"]["ready"] and job["plan"]["method"] == "copy",
                         "Preflight approved unchanged bytes already known to exceed this preset's maximum")

    @unittest.skipUnless(PHASE >= 2, "Scheduled for hours 4–8")
    def test_phase2_real_quicktime_mov_is_remuxed_to_mp4_without_reencoding(self):
        media = self.source / "quicktime.mov"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(self.synthetic / "06_unchanged.mp4"),
                        "-map", "0", "-c", "copy", "-f", "mov", str(media)],
                       check=True, capture_output=True, timeout=30)
        shutil.copyfile(self.synthetic / "06_unchanged.srt", media.with_suffix(".srt"))
        source_probe = fresh_probe(media)
        self.assertEqual(source_probe["format"]["tags"]["major_brand"].strip(), "qt")
        session = self.session()
        job = session.import_folder(self.source, [self.small_reels], {media.name: self.adjustments["06_unchanged.mp4"]})[0]
        self.assertEqual(job["plan"]["method"], "remux")
        self.assertFalse(job["plan"]["video_encode"])
        self.assertFalse(job["plan"]["audio_encode"])
        session.approve()
        session.run()
        output = self.output_for(self.assert_complete(session)[0])
        self.assert_media(output, 180, 320, 30)
        self.assertNotEqual(fresh_probe(output)["format"]["tags"]["major_brand"].strip(), "qt")
        self.assertEqual(self.encoded_packet_hashes(media, "v:0"), self.encoded_packet_hashes(output, "v:0"))
        self.assertEqual(self.encoded_packet_hashes(media, "a:0"), self.encoded_packet_hashes(output, "a:0"))

    @unittest.skipUnless(PHASE >= 2, "Scheduled for hours 4–8")
    def test_phase2_attached_cover_is_omitted_and_real_video_index_is_selected(self):
        cover = self.case / "cover.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-filter_threads", "1", "-f", "lavfi", "-i",
                        "color=c=red:s=64x64:d=1", "-frames:v", "1", "-c:v", "mjpeg", "-threads:v", "2", "-update", "1", str(cover)],
                       check=True, capture_output=True, timeout=30)
        media = self.source / "audio_first_with_cover.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(self.synthetic / "06_unchanged.mp4"),
                        "-i", str(cover), "-map", "0:a:0", "-map", "0:v:0", "-map", "1:v:0", "-c", "copy",
                        "-disposition:v:1", "attached_pic", str(media)], check=True, capture_output=True, timeout=30)
        shutil.copyfile(self.synthetic / "06_unchanged.srt", media.with_suffix(".srt"))
        probe = fresh_probe(media)
        self.assertTrue(any(s.get("disposition", {}).get("attached_pic") for s in probe["streams"]))
        real_video = next(s for s in probe["streams"] if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic"))
        self.assertNotEqual(real_video["index"], 0, "The fixture did not exercise a nonzero absolute video index")
        session = self.session()
        job = session.import_folder(self.source, [self.small_reels], {media.name: self.adjustments["06_unchanged.mp4"]})[0]
        self.assertEqual(job["inspection"]["video"]["index"], real_video["index"])
        self.assertTrue(any(issue["code"] == "extra_streams" for issue in job["plan"]["issues"]))
        session.approve()
        session.run()
        output = self.output_for(self.assert_complete(session)[0])
        self.assert_media(output, 180, 320, 30)
        self.assertEqual(self.encoded_packet_hashes(media, real_video["index"]), self.encoded_packet_hashes(output, "v:0"))

    @unittest.skipUnless(PHASE >= 2, "Scheduled for hours 4–8")
    def test_phase2_rotation_override_restores_actual_upright_pixels(self):
        adjustments = self.copy_sources("03_incorrect_rotation")
        session = self.session()
        session.import_folder(self.source, [self.small_reels, self.small_linkedin], adjustments)
        session.approve()
        session.run()
        jobs = self.assert_complete(session)
        self.assertEqual(len(jobs), 2)
        for job in jobs:
            output = self.output_for(job)
            preset = job["preset"]
            self.assert_media(output, preset["width"], preset["height"], preset["fps"])
            result = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-ss", "0.2",
                                     "-i", str(output), "-frames:v", "1", "-vf", "scale=90:160",
                                     "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
                                    check=True, capture_output=True, timeout=30)
            image = result.stdout
            def pixel(x, y):
                offset = (y * 90 + x) * 3
                return image[offset:offset + 3]
            self.assertEqual(len(image), 90 * 160 * 3)
            self.assertTrue(all(value > 220 for value in pixel(45, 24)),
                            "The authored arrow's top was rotated sideways despite normalized output metadata")
            self.assertLess(pixel(45, 96)[0], 100, "The arrow is no longer in its authored upright location")

    @unittest.skipUnless(PHASE >= 2, "Scheduled for hours 4–8")
    def test_phase2_anamorphic_display_aspect_is_preserved_without_squeezing(self):
        from magic_encoder.core import video_filter
        media = self.source / "anamorphic.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-threads", "2", "-filter_threads", "1",
                        "-i", str(self.synthetic / "06_unchanged.mp4"), "-vf", "setsar=2", "-c:v", "libx264",
                        "-threads:v", "2", "-crf", "23", "-c:a", "copy", str(media)],
                       check=True, capture_output=True, timeout=60)
        shutil.copyfile(self.synthetic / "06_unchanged.srt", media.with_suffix(".srt"))
        session = self.session()
        session.import_folder(self.source, [self.small_reels], {media.name: self.adjustments["06_unchanged.mp4"]})
        session.approve()
        session.run()
        job = self.assert_complete(session)[0]
        output = self.output_for(job)
        self.assert_media(output, 180, 320, 30)
        result = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
                                 "-ss", "0.2", "-i", str(output), "-vf", "scale=90:160", "-frames:v", "1",
                                 "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
                                check=True, capture_output=True, timeout=30)
        def pixel(x, y):
            offset = (y * 90 + x) * 3
            return result.stdout[offset:offset + 3]
        # 180x320 with SAR2 is displayed360x320 (9:8). Fitting in a9:16
        # target produces a180x160 image centered within320pixels ofheight.
        self.assertTrue(all(channel < 10 for channel in pixel(45, 24)),
                        "Square output metadata concealed a horizontally squeezed anamorphic image")
        self.assertTrue(all(channel > 220 for channel in pixel(45, 52)),
                        "The authored arrow did not move to its correct letterboxed position")
        # The GUI calls the shared helper with its saved plan, without a
        # separate inspection argument. Its proposed preview must agree too.
        preview_filter = video_filter(job["plan"], job["preset"])
        preview = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
                                  "-ss", "0.2", "-noautorotate", "-display_rotation:v:0", "0", "-i", str(media),
                                  "-vf", preview_filter + ",scale=90:160", "-frames:v", "1", "-pix_fmt", "rgb24",
                                  "-f", "rawvideo", "pipe:1"], check=True, capture_output=True, timeout=30)
        for x, y, white in ((45, 24, False), (45, 52, True)):
            offset = (y * 90 + x) * 3
            value = preview.stdout[offset:offset + 3]
            self.assertEqual(len(value), 3)
            self.assertTrue(all(channel > 220 for channel in value) if white else all(channel < 10 for channel in value),
                            "Proposed-fix preview geometry differs from the actual DAR-preserving export")

    @unittest.skipUnless(PHASE >= 2, "Scheduled for hours 4–8")
    def test_phase2_missing_invalid_utf8_and_overlapping_captions_are_blockers(self):
        cases = {"missing": None, "invalid_utf8": b"\xff\xfe\xfa", "overlap":
                 b"1\n00:00:00,500 --> 00:00:02,500\nBLUE PANEL\n\n2\n00:00:02,000 --> 00:00:03,000\nGREEN PANEL\n"}
        for name, captions in cases.items():
            with self.subTest(name=name):
                folder = self.source / name
                folder.mkdir()
                shutil.copyfile(self.synthetic / "06_unchanged.mp4", folder / "clip.mp4")
                if captions is not None:
                    (folder / "clip.srt").write_bytes(captions)
        session = self.session()
        session.import_folder(self.source, [self.small_reels])
        session.approve()
        session.run()
        self.assertEqual(len(session.jobs()), 3)
        self.assertEqual({row["status"] for row in session.jobs()}, {"blocked"})
        self.assertFalse(list((self.project / "delivery").rglob("*.mp4")))

    @unittest.skipUnless(PHASE >= 2 and Path("/proc").is_dir(), "Linux real-process cancel test, hours 4–8")
    def test_phase2_cancel_active_encode_retry_and_preserve_successful_output(self):
        adjustments = self.copy_sources("06_unchanged", full=True)
        # A source already conforming at the destination completes first. Queue
        # the large conversion separately after its immutable output is proven.
        session = self.session()
        session.import_folder(self.source, [self.defaults["reels"]], adjustments)
        session.approve()
        session.run()
        completed = self.assert_complete(session)[0]
        retained = self.output_for(completed)
        retained_hash = fingerprint(retained)
        adjustments = self.copy_sources("01_wrong_dimensions", full=True)
        session.import_folder(self.source, [self.defaults["reels"]], {**self.adjustments, **adjustments})
        session.approve()
        jobs = session.jobs()
        pending = next(row for row in jobs if row["source_name"] == "01_wrong_dimensions.mp4")
        errors = []
        def export():
            try:
                session.run()
            except BaseException as error:
                errors.append(error)
        worker = threading.Thread(target=export)
        worker.start()
        deadline = time.monotonic() + 30
        observed = []
        while time.monotonic() < deadline and worker.is_alive():
            observed = active_encoder_for(self.project)
            if observed:
                break
            time.sleep(.01)
        self.assertTrue(observed, "The test did not observe a real active FFmpeg encode")
        session.cancel(pending["id"])
        worker.join(30)
        self.assertFalse(worker.is_alive(), "Cancel failed to terminate the encode")
        self.assertFalse(errors, errors)
        row = next(job for job in session.jobs() if job["id"] == pending["id"])
        self.assertEqual(row["status"], "cancelled")
        self.assertEqual(fingerprint(retained), retained_hash)
        session.retry(pending["id"])
        session.run()
        self.assert_complete(session)
        self.assertEqual(fingerprint(retained), retained_hash)

    @unittest.skipUnless(PHASE >= 3, "Scheduled for hours 8–12")
    def test_phase3_two_destinations_actual_frames_and_delivery_zip(self):
        adjustments = self.copy_sources(*sorted(path.stem for path in self.synthetic.glob("*.mp4")))
        before = self.source_hashes()
        session = self.session()
        session.import_folder(self.source, [self.small_reels, self.small_linkedin], adjustments)
        session.approve()
        session.run()
        jobs = self.assert_complete(session)
        self.assertEqual(len(jobs), 12)
        for job in jobs:
            preset = job["preset"]
            output = self.output_for(job)
            self.assert_media(output, preset["width"], preset["height"], preset["fps"])
            self.assert_actual_panel_events(job, output)
            self.assertGreaterEqual(output.stat().st_size, preset["min_bytes"])
            self.assertLessEqual(output.stat().st_size, preset["max_bytes"])
        session.verify_delivery()
        package = Path(session.package_zip())
        with zipfile.ZipFile(package) as archive:
            names = archive.namelist()
            manifests = [name for name in names if Path(name).name == "manifest.json"]
            self.assertEqual(len(manifests), 1)
            manifest = json.loads(archive.read(manifests[0]))
            manifest_text = json.dumps(manifest, ensure_ascii=False)
            entries = {entry["job_id"]: entry for entry in manifest["entries"]}
            self.assertEqual(set(entries), {job["id"] for job in jobs})
            self.assertIs(manifest["all_complete"], True)
            self.assertEqual(len([name for name in names if name.endswith(".mp4")]), 12)
            self.assertEqual(len([name for name in names if name.endswith(".srt")]), 12)
            self.assertTrue(all(not Path(name).is_absolute() and ".." not in Path(name).parts for name in names))
            self.assertTrue(all(not name.endswith((".sqlite", ".db", ".tmp")) for name in names))
            self.assertIsNone(archive.testzip())
            for job in jobs:
                entry = entries[job["id"]]
                self.assertEqual(entry["status"], "complete")
                self.assertIs(entry["verification"]["ok"], True)
                self.assertEqual(entry["output"], self.output_for(job).relative_to(self.project / "delivery").as_posix())
                self.assertEqual(entry["output_sha256"], fingerprint(self.output_for(job)))
                self.assertEqual(entry["caption_sha256"], fingerprint(self.output_for(job).with_suffix(".srt")))
                for path in (self.output_for(job), self.output_for(job).with_suffix(".srt")):
                    relative = path.relative_to(self.project / "delivery").as_posix()
                    matching = [name for name in names if name == relative or name.endswith("/" + relative)]
                    self.assertEqual(len(matching), 1, relative)
                    actual_hash = fingerprint(path)
                    self.assertEqual(hashlib.sha256(archive.read(matching[0])).hexdigest(), actual_hash)
                    self.assertIn(actual_hash, manifest_text, f"Manifest omitted actual output hash for {relative}")
        self.assertEqual(self.source_hashes(), before)

    @unittest.skipUnless(PHASE >= 3, "Scheduled for hours 8–12")
    def test_phase3_changed_output_rejected_by_fresh_verify_and_zip(self):
        adjustments = self.copy_sources("06_unchanged")
        before = self.source_hashes()
        session = self.session()
        session.import_folder(self.source, [self.small_reels], adjustments)
        session.approve()
        session.run()
        output = self.output_for(self.assert_complete(session)[0])
        original_output_hash = fingerprint(output)
        # Appending keeps the MP4 decodable, so a superficial geometry/decode
        # check cannot conceal a completed output changed after its receipt.
        output.write_bytes(output.read_bytes() + b"CHANGED AFTER SUCCESSFUL POSTFLIGHT")
        self.assertNotEqual(fingerprint(output), original_output_hash)
        with self.assertRaises(self.EncoderError):
            session.package_zip()
        try:
            verification = session.verify_delivery()
        except self.EncoderError:
            pass
        else:
            self.assertIs(verification.get("ok"), False, "Fresh verify accepted a changed completed output")
        self.assertEqual(self.source_hashes(), before)

    @unittest.skipUnless(PHASE >= 3 and Path("/proc").is_dir(), "Linux process-group crash recovery, hours 8–12")
    def test_phase3_sigkill_real_encoder_then_resume_without_touching_completed_file(self):
        # Put an unchanged source first so the crash happens after one successful
        # atomic output and during the next real FFmpeg encode.
        full = ROOT / "fixtures" / "campaign"
        for extension in (".mp4", ".srt"):
            shutil.copyfile(full / ("06_unchanged" + extension), self.source / ("00_unchanged" + extension))
            shutil.copyfile(full / ("01_wrong_dimensions" + extension), self.source / ("01_wrong_dimensions" + extension))
        adjustments = {"00_unchanged.mp4": self.adjustments["06_unchanged.mp4"],
                       "01_wrong_dimensions.mp4": self.adjustments["01_wrong_dimensions.mp4"]}
        before = self.source_hashes()
        source_hash = fingerprint(self.source / "00_unchanged.mp4")
        child_script = """
import json,sys
from pathlib import Path
from magic_encoder.core import EncoderSession,Preset
s=EncoderSession(Path(sys.argv[1]))
s.import_folder(Path(sys.argv[2]),[Preset.from_dict(json.loads(sys.argv[3]))],json.loads(sys.argv[4]))
s.approve()
s.run(on_event=lambda event: print(json.dumps(event,default=str),flush=True))
s.close()
"""
        runner = subprocess.Popen([sys.executable, "-c", child_script, str(self.project), str(self.source),
                                   json.dumps(self.defaults["reels"].to_dict()), json.dumps(adjustments)],
                                  cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        retained = None
        observed = []
        try:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline and runner.poll() is None:
                for candidate in self.project.rglob("*.mp4"):
                    try:
                        if fingerprint(candidate) == source_hash:
                            retained = candidate
                            break
                    except FileNotFoundError:
                        pass
                observed = active_encoder_for(self.project)
                if retained is not None and observed:
                    break
                time.sleep(.01)
            if retained is None or not observed:
                if runner.poll() is None:
                    os.killpg(runner.pid, signal.SIGKILL)
                stdout, stderr = runner.communicate(timeout=10)
                self.fail("Could not prove completed-output plus active-FFmpeg crash point: "
                          + stdout.decode(errors="replace")[-2000:] + stderr.decode(errors="replace")[-2000:])
            self.assertTrue(retained.is_file())
            retained_hash = fingerprint(retained)
            os.killpg(runner.pid, signal.SIGKILL)
            runner.communicate(timeout=10)
            deadline = time.monotonic() + 5
            while active_encoder_for(self.project) and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertFalse(active_encoder_for(self.project), "Crash test left an encoder process running")
            session = self.session()
            session.run()
            jobs = self.assert_complete(session)
            self.assertEqual(len(jobs), 2)
            self.assertEqual(fingerprint(retained), retained_hash, "Resume rewrote a completed delivery file")
            for job in jobs:
                self.assert_media(self.output_for(job), 1080, 1920, 30)
            self.assertEqual(self.source_hashes(), before)
        finally:
            if runner.poll() is None:
                os.killpg(runner.pid, signal.SIGKILL)
                runner.communicate(timeout=10)
            # Only verified task-owned encodes whose command line names this
            # unique temporary project are eligible for fallback cleanup.
            for pid in active_encoder_for(self.project):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


if __name__ == "__main__":
    unittest.main()
