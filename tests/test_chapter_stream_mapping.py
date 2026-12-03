"""Explicit A/V mapping must omit MP4 chapter references as well as data.

Fixtures are locally authored CC0 pictures, noise and captions. Independent
system FFprobe checks the chapters and compressed packet hashes, while system
FFmpeg decodes every exported frame/sample with strict error handling.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from magic_encoder.core import EncoderSession, Preset

PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def command(arguments):
    result = subprocess.run([str(arg) for arg in arguments], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=90)
    if result.returncode or result.stderr.strip():
        raise AssertionError(f"Media command failed ({result.returncode}): {arguments!r}\n"
                             + result.stderr.decode(errors="replace"))
    return result.stdout


def probe(path):
    return json.loads(command(["ffprobe", "-v", "error", "-show_streams", "-show_chapters",
                               "-of", "json", path]))


def packet_hashes(path, selector):
    data = json.loads(command(["ffprobe", "-v", "error", "-select_streams", selector,
                               "-show_packets", "-show_data_hash", "sha256", "-show_entries",
                               "packet=data_hash", "-of", "json", path]))
    return [packet["data_hash"] for packet in data["packets"]]


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


@unittest.skipUnless(PHASE >= 2, "Reviewed stream mapping, hours 4–8")
class ChapterStreamMappingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Independent local FFmpeg and FFprobe are required")
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-chapter-mapping-")
        cls.root = Path(cls.workspace.name)
        cls.good_folder = cls.root / "good-source"
        cls.chapter_folder = cls.root / "chapter-source"
        cls.good_folder.mkdir()
        cls.chapter_folder.mkdir()
        cls.good = cls.good_folder / "authored.mp4"
        command(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1",
                 "-f", "lavfi", "-i", "color=c=blue:s=64x64:r=30:d=2",
                 "-f", "lavfi", "-i", "anoisesrc=color=white:amplitude=0.1:r=48000:d=2:seed=43",
                 "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
                 "-threads:v", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192000",
                 "-ac", "2", "-ar", "48000", "-threads:a", "2", cls.good])
        metadata = cls.root / "chapters.ffmetadata"
        metadata.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\ntitle=Blue first\n"
                            "[CHAPTER]\nTIMEBASE=1/1000\nSTART=1000\nEND=2000\ntitle=Blue second\n")
        cls.chaptered = cls.chapter_folder / "two chapters.mp4"
        command(["ffmpeg", "-v", "error", "-nostdin", "-n", "-i", cls.good, "-f", "ffmetadata", "-i", metadata,
                 "-map", "0:v:0", "-map", "0:a:0", "-map_metadata", "1", "-map_chapters", "1", "-c", "copy", cls.chaptered])
        cls.captions = b"1\r\n00:00:00,250 --> 00:00:01,750\r\nAuthored blue picture\r\n"
        cls.good.with_suffix(".srt").write_bytes(cls.captions)
        cls.chaptered.with_suffix(".srt").write_bytes(cls.captions)
        actual = probe(cls.chaptered)
        if ([stream["codec_type"] for stream in actual["streams"]] != ["video", "audio", "data"]
                or len(actual.get("chapters", [])) != 2):
            raise AssertionError("Authored fixture lacks its real MP4 chapter data track")
        cls.preset = Preset(id="chapter-contract", name="Chapter mapping contract", width=64, height=64,
                            min_duration=1, max_duration=3, duration_seconds=2)

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def check_queue(self, transcode):
        original_paths = [path for folder in (self.good_folder, self.chapter_folder) for path in folder.iterdir()]
        original_before = {path: fingerprint(path) for path in original_paths}
        project = self.root / ("project-transcode" if transcode else "project-remux")
        with EncoderSession(project) as session:
            prior = session.import_folder(self.good_folder, [self.preset])[0]
            self.assertEqual(prior["plan"]["method"], "copy")
            session.approve(); session.run()
            completed = session.jobs()[0]
            self.assertEqual(completed["status"], "complete", completed.get("error"))
            self.assertEqual(Path(completed["output"]).read_bytes(), self.good.read_bytes())
            prior_before = {path: fingerprint(path) for path in Path(completed["output"]).parent.iterdir() if path.is_file()}

            preset = replace(self.preset, id="chapter-transcode", width=96, height=96) if transcode else self.preset
            row = session.import_folder(self.chapter_folder, [preset])[0]
            self.assertTrue(row["plan"]["ready"], row["plan"])
            self.assertEqual(row["plan"]["method"], "transcode" if transcode else "remux")
            self.assertEqual(row["plan"]["video_encode"], transcode)
            self.assertFalse(row["plan"]["audio_encode"], "Fixture audio must remain stream-copy compatible")
            self.assertTrue(any(issue["code"] == "extra_streams" for issue in row["plan"]["issues"]))
            session.approve(row["id"]); session.run()
            job = next(job for job in session.jobs() if job["id"] == row["id"])
            self.assertEqual(job["status"], "complete", job.get("error"))
            output = Path(job["output"])
            actual = probe(output)
            self.assertEqual([stream["codec_type"] for stream in actual["streams"]], ["video", "audio"])
            self.assertEqual(actual.get("chapters", []), [], "Excluded source chapters must not leave dangling MP4 references")
            self.assertEqual((actual["streams"][0]["width"], actual["streams"][0]["height"]),
                             (preset.width, preset.height))
            if not transcode:
                self.assertEqual(packet_hashes(self.chaptered, "v:0"), packet_hashes(output, "v:0"))
            self.assertEqual(packet_hashes(self.chaptered, "a:0"), packet_hashes(output, "a:0"))
            self.assertEqual(output.with_suffix(".srt").read_bytes(), self.captions)
            command(["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-err_detect", "explode",
                     "-threads", "2", "-filter_threads", "1", "-i", output,
                     "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"])
            fresh = session.verify_delivery()
            self.assertTrue(fresh["ok"], fresh)
            self.assertTrue(job["verification"]["ok"], job["verification"])
            self.assertEqual(prior_before, {path: fingerprint(path) for path in prior_before},
                             "Prior successful media, SRT or receipt changed")
        self.assertEqual(original_before, {path: fingerprint(path) for path in original_before},
                         "Chapter omission changed a source file")

    def test_phase2_chaptered_compatible_tracks_remux_without_chapter_references(self):
        self.check_queue(transcode=False)

    def test_phase2_chaptered_geometry_conversion_omits_chapters_and_preserves_audio_packets(self):
        self.check_queue(transcode=True)


if __name__ == "__main__":
    unittest.main()
