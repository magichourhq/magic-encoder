"""Real delivery of valid Unicode source names near the filesystem byte limit.

The pictures, tone and captions are authored synthetic CC0 test fixtures.
Independent system FFmpeg decodes the delivered media, including conversions.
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
import zipfile

from magic_encoder import core

PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def media_command(arguments):
    result = subprocess.run([str(a) for a in arguments], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=60)
    if result.returncode or result.stderr.strip():
        raise AssertionError(f"Media command failed ({result.returncode}): {arguments!r}\n"
                             + result.stderr.decode(errors="replace"))
    return result.stdout


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def regular_files(folder):
    return {path: fingerprint(path) for path in folder.rglob("*") if path.is_file()}


def independently_check(job):
    path = Path(job["output"])
    measured = json.loads(media_command([
        "ffprobe", "-v", "error", "-threads", "2", "-count_frames", "-show_entries",
        "stream=codec_type,codec_name,width,height,nb_read_frames,avg_frame_rate,sample_rate,channels",
        "-of", "json", path]))
    videos = [stream for stream in measured["streams"] if stream["codec_type"] == "video"]
    audios = [stream for stream in measured["streams"] if stream["codec_type"] == "audio"]
    assert len(videos) == 1 and len(audios) == 1, measured
    video, audio = videos[0], audios[0]
    expected = job["preset"]
    assert (video["width"], video["height"]) == (expected["width"], expected["height"]), measured
    assert int(video["nb_read_frames"]) == int(2 * expected["fps"]), measured
    assert video["codec_name"] == "h264" and audio["codec_name"] == "aac", measured
    assert (int(audio["sample_rate"]), audio["channels"]) == (48000, 2), measured
    media_command(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
                   "-i", path, "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"])


@unittest.skipUnless(PHASE >= 2, "Bounded generated delivery names, hours 4–8")
class OutputNameBoundsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Independent local FFmpeg and ffprobe are required")
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-name-bounds-")
        cls.base = Path(cls.workspace.name)
        cls.sources = cls.base / "sources"
        cls.sources.mkdir()
        source = cls.sources / ("\U00020000" * 62 + ".mp4")
        media_command(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1",
                       "-f", "lavfi", "-i", "testsrc2=s=64x64:r=30:d=2",
                       "-f", "lavfi", "-i", "sine=f=440:r=48000:d=2",
                       "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
                       "-threads:v", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192000",
                       "-ac", "2", "-threads:a", "2", "-movflags", "+faststart", source])
        names = [source.name, "\U00020000" * 61 + "\U00020001.mp4", "campaign-pass.mp4"]
        cls.caption_bytes = b"1\r\n00:00:00,250 --> 00:00:01,500\r\nCC0 source preserved\r\n"
        for name in names:
            path = cls.sources / name
            if path != source:
                shutil.copyfile(source, path)
            path.with_suffix(".srt").write_bytes(cls.caption_bytes)

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def preset(self, identity, *, converted=False):
        return core.Preset(id=identity, name="CC0 source naming delivery", width=80 if converted else 64,
                           height=96 if converted else 64, fps=25 if converted else 30,
                           duration_seconds=2, min_duration=1, max_duration=3)

    def assert_unchanged(self, files):
        for path, before in files.items():
            self.assertEqual(fingerprint(path), before, str(path))

    def test_long_names_copy_and_convert_to_distinct_verified_outputs_and_utf8_zip(self):
        originals = regular_files(self.sources)
        self.assertEqual(max(len(path.name.encode("utf-8")) for path in originals), 252)
        with core.EncoderSession(self.base / "project-copy-convert") as session:
            rows = session.import_folder(self.sources, [self.preset("same"), self.preset("converted", converted=True)])
            self.assertEqual(len(rows), 6)
            self.assertTrue(all(row["plan"]["ready"] for row in rows), rows)
            self.assertTrue(all(row["plan"]["method"] == "copy" for row in rows if row["target"] == "same"))
            self.assertTrue(all(row["plan"]["video_encode"] for row in rows if row["target"] == "converted"))
            self.assertEqual(session.approve(), 6)
            session.run()
            jobs = session.jobs()
            self.assertTrue(all(job["status"] == "complete" for job in jobs), jobs)
            self.assertEqual(len({job["output"] for job in jobs}), 6)
            self.assertEqual(len({Path(job["output"]).stem for job in jobs if job["source_name"] != "campaign-pass.mp4"}), 1,
                             "Fixture should exercise names with the same shortened prefix")
            for job in jobs:
                output = Path(job["output"])
                self.assertLessEqual(len(output.parent.name.encode("utf-8")), 85)
                self.assertLessEqual(len(output.name.encode("utf-8")), 68)
                self.assertEqual(output.with_suffix(".srt").read_bytes(), self.caption_bytes)
                self.assertEqual(job["source_name"], Path(job["source_path"]).name)
                if job["source_name"] == "campaign-pass.mp4":
                    self.assertEqual(output.name, "campaign-pass.mp4", "Existing ASCII naming changed")
                if job["target"] == "same":
                    self.assertEqual(core.sha256(output), originals[Path(job["source_path"])][0])
                independently_check(job)
            self.assertTrue(session.verify_delivery()["ok"])
            with zipfile.ZipFile(session.package_zip()) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                self.assertIn("𠀀", json.dumps(manifest, ensure_ascii=False))
                for job in jobs:
                    for path in (Path(job["output"]), Path(job["output"]).with_suffix(".srt")):
                        name = path.relative_to(session.delivery_dir).as_posix()
                        self.assertEqual(archive.read(name), path.read_bytes())
                        if job["source_name"] != "campaign-pass.mp4":
                            self.assertTrue(archive.getinfo(name).flag_bits & 0x800, "ZIP filename lacks UTF-8 flag")
            self.assert_unchanged(originals)

    def test_cancel_then_retry_preserves_originals_prior_success_and_occupied_destination(self):
        single = self.base / "single-source"
        single.mkdir()
        original = next(path for path in self.sources.glob("*.mp4") if len(path.name.encode("utf-8")) == 252)
        source = single / original.name
        shutil.copyfile(original, source)
        source.with_suffix(".srt").write_bytes(self.caption_bytes)
        originals = regular_files(single)
        with core.EncoderSession(self.base / "project-cancel-retry") as session:
            control = session.import_folder(single, [self.preset("prior")])[0]
            session.approve(control["id"])
            session.run()
            prior = session.jobs()[0]
            self.assertEqual(prior["status"], "complete", prior)
            protected = regular_files(Path(prior["output"]).parent)
            target = session.import_folder(single, [self.preset("retry", converted=True)])[0]
            self.assertTrue(target["plan"]["video_encode"])
            session.approve(target["id"])
            cancelled = []

            def cancel_after_real_encoding(event):
                if event.get("job_id") == target["id"] and event.get("status") == "checking" and not cancelled:
                    cancelled.append(True)
                    session.cancel(target["id"])

            session.run(cancel_after_real_encoding)
            failed = next(job for job in session.jobs() if job["id"] == target["id"])
            self.assertEqual(cancelled, [True], "Real conversion did not reach output checking")
            self.assertEqual(failed["status"], "cancelled", failed)
            self.assertFalse(Path(failed["output"]).parent.exists(), "Cancelled conversion committed an output")
            self.assertFalse(any(session.staging_dir.iterdir()), "Cancelled attempt staging was retained")
            # A caller-owned folder appears before retry. Its bytes must survive.
            occupied = Path(failed["output"])
            occupied.parent.mkdir(parents=True)
            occupied.write_bytes(b"existing external media must remain unchanged")
            occupied.with_suffix(".srt").write_bytes(b"existing external caption")
            protected.update(regular_files(occupied.parent))
            session.retry(target["id"])
            retry = next(job for job in session.jobs() if job["id"] == target["id"])
            self.assertNotEqual(retry["output"], failed["output"])
            self.assertIn(failed["output_relative"], retry["retained_prior_outputs"])
            session.run()
            complete = next(job for job in session.jobs() if job["id"] == target["id"])
            self.assertEqual(complete["status"], "complete", complete)
            independently_check(complete)
            self.assertEqual(Path(complete["output"]).with_suffix(".srt").read_bytes(), self.caption_bytes)
            self.assert_unchanged({**originals, **protected})

    def test_multibyte_boundary_retains_whole_characters_and_existing_ascii_limit(self):
        folder = self.base / "byte-boundary"
        folder.mkdir()
        original = self.sources / "campaign-pass.mp4"
        for name in ("中" * 83 + ".mp4", "A" * 78 + ".mp4"):
            source = folder / name
            shutil.copyfile(original, source)
            source.with_suffix(".srt").write_bytes(self.caption_bytes)
        originals = regular_files(folder)
        with core.EncoderSession(self.base / "project-byte-boundary") as session:
            self.assertEqual(len(session.import_folder(folder, [self.preset("boundary")])), 2)
            self.assertEqual(session.approve(), 2)
            session.run()
            for job in session.jobs():
                self.assertEqual(job["status"], "complete", job)
                output = Path(job["output"])
                expected_stem = "中" * 21 if job["source_name"].startswith("中") else "A" * 64
                self.assertEqual(output.stem, expected_stem)
                self.assertEqual(output.with_suffix(".srt").read_bytes(), self.caption_bytes)
                independently_check(job)
            self.assert_unchanged(originals)


if __name__ == "__main__":
    unittest.main()
