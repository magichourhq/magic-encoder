"""Real SDR exports must describe their codec and pixel-format conversion.

The source pictures, tone, and captions are authored CC0 regression fixtures.
"""
from __future__ import annotations

import hashlib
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
    return {p.relative_to(folder).as_posix():
            (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in folder.rglob("*") if p.is_file()}


def packet_hashes(path, stream):
    result = json.loads(media(["ffprobe", "-v", "error", "-threads", "2", "-select_streams", stream,
                               "-show_packets", "-show_data_hash", "sha256", "-show_entries",
                               "packet=data_hash", "-of", "json", path]))
    hashes = [packet["data_hash"] for packet in result["packets"]]
    assert hashes, "The real source must contain packets"
    return hashes


@unittest.skipUnless(PHASE >= 2, "Explicit proposed video conversions, hours 4–8")
class VideoConversionPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Independent local FFmpeg and ffprobe are required")
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-video-preview-")
        cls.base = Path(cls.workspace.name)
        cls.authored = cls.base / "authored"
        cls.authored.mkdir()
        common = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1"]
        compatible = cls.authored / "compatible.mp4"
        media(common + ["-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=2",
                        "-f", "lavfi", "-i", "sine=f=880:r=48000:d=2",
                        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
                        "-threads:v", "2", "-pix_fmt", "yuv420p", "-color_primaries", "bt709",
                        "-color_trc", "bt709", "-colorspace", "bt709", "-c:a", "aac", "-threads:a", "2",
                        "-b:a", "192000", "-ac", "2", compatible])
        for name, arguments in (
                ("mpeg4.mp4", ["-c:v", "mpeg4", "-q:v", "3", "-pix_fmt", "yuv420p"]),
                ("h264-444.mp4", ["-c:v", "libx264", "-preset", "ultrafast", "-profile:v", "high444",
                                  "-pix_fmt", "yuv444p"])):
            media(common + ["-i", compatible, "-map", "0:v:0", "-map", "0:a:0", *arguments,
                            "-threads:v", "2", "-color_primaries", "bt709", "-color_trc", "bt709",
                            "-colorspace", "bt709", "-c:a", "copy", cls.authored / name])
        cls.caption_bytes = b"1\r\n00:00:00,250 --> 00:00:01,500\r\nCC0 synthetic SDR pattern and tone\r\n"
        for path in cls.authored.glob("*.mp4"):
            path.with_suffix(".srt").write_bytes(cls.caption_bytes)
        cls.originals = fingerprint(cls.authored)

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def deliver(self, name, expected_codec, expected_pixel_format, expected_message):
        source = self.base / ("source-" + Path(name).stem)
        source.mkdir()
        for suffix in (".mp4", ".srt"):
            original = (self.authored / name).with_suffix(suffix)
            shutil.copyfile(original, (source / name).with_suffix(suffix))
        before = fingerprint(source)
        preset = core.Preset(id="sdr-review", name="Authored SDR review", width=160, height=90,
                             fps=30, duration_seconds=2, min_duration=1, max_duration=3)
        with core.EncoderSession(self.base / ("project-" + Path(name).stem)) as session:
            row = session.import_folder(source, [preset])[0]
            video, plan = row["inspection"]["video"], row["plan"]
            self.assertEqual((video["codec"], video["pix_fmt"]), (expected_codec, expected_pixel_format))
            self.assertEqual((video["width"], video["height"], video["sample_aspect_ratio"]), (160, 90, "1:1"))
            self.assertTrue(video["constant_fps"])
            self.assertAlmostEqual(video["measured_fps"], 30, places=3)
            self.assertEqual(video["rotation"], 0)
            self.assertTrue(plan["ready"], plan)
            self.assertFalse(plan["audio_encode"], plan)
            if expected_message:
                self.assertIn(expected_message, plan["fixes"])
                self.assertEqual(plan["method"], "transcode")
                self.assertTrue(plan["video_encode"])
                self.assertIn("Stream-copy the compatible audio without re-encoding", plan["fixes"])
            else:
                self.assertEqual(plan["method"], "copy")
                self.assertFalse(plan["video_encode"])
                self.assertEqual(plan["fixes"], ["Keep the media bytes unchanged; copy the original file"])
            self.assertEqual(session.approve(row["id"]), 1)
            session.run()
            done = session.jobs()[0]
            self.assertEqual(done["status"], "complete", done)
            output = Path(done["output"])
            independent = json.loads(media(["ffprobe", "-v", "error", "-threads", "2", "-count_frames",
                                             "-show_streams", "-of", "json", output]))
            videos = [v for v in independent["streams"] if v["codec_type"] == "video"]
            audios = [a for a in independent["streams"] if a["codec_type"] == "audio"]
            self.assertEqual(len(videos), 1)
            self.assertEqual(len(audios), 1)
            self.assertEqual(len(independent["streams"]), 2)
            video = videos[0]
            self.assertEqual((video["codec_name"], video["pix_fmt"], video["width"], video["height"],
                              int(video["nb_read_frames"]), video["sample_aspect_ratio"]),
                             ("h264", "yuv420p", 160, 90, 60, "1:1"))
            self.assertEqual(packet_hashes(source / name, "a:0"), packet_hashes(output, "a:0"))
            self.assertEqual(output.with_suffix(".srt").read_bytes(), self.caption_bytes)
            media(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
                   "-xerror", "-err_detect", "explode", "-i", output, "-map", "0:v:0", "-map", "0:a:0",
                   "-f", "null", "-"])
            if not expected_message:
                self.assertEqual(core.sha256(output), core.sha256(source / name))
            self.assertTrue(session.verify_delivery()["ok"])
        self.assertEqual(fingerprint(source), before)
        self.assertEqual(fingerprint(self.authored), self.originals)

    def test_codec_change_is_listed_before_real_h264_delivery(self):
        self.deliver("mpeg4.mp4", "mpeg4", "yuv420p", "Re-encode video from mpeg4 to H.264")

    def test_pixel_format_change_is_listed_before_real_8bit_420_delivery(self):
        self.deliver("h264-444.mp4", "h264", "yuv444p",
                     "Convert video pixel format from yuv444p to 8-bit yuv420p (4:2:0)")

    def test_compatible_media_stays_an_unchanged_copy(self):
        self.deliver("compatible.mp4", "h264", "yuv420p", None)
