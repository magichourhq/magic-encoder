"""Actual delivery folders distinguish verified items from blocking contents."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
import zipfile

from magic_encoder.core import EncoderError, EncoderSession, Preset

PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def execute(*arguments):
    return subprocess.run(arguments, check=True, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60).stdout


def identity(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode):
        return ("symlink", os.readlink(path), info.st_mtime_ns)
    return ("file", hashlib.sha256(path.read_bytes()).hexdigest(), info.st_mtime_ns)


@unittest.skipUnless(PHASE >= 3, "Whole delivery folder inventory, hours 8–12")
class DeliveryInventoryContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Independent system FFmpeg/ffprobe are required")
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-folder-inventory-")
        cls.root = Path(cls.workspace.name)
        cls.base = cls.root / "authored-test-pattern.mp4"
        execute("ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
                "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=30:duration=2",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
                "-threads:v", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                "-threads:a", "2", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(cls.base))
        cls.caption = b"1\n00:00:00,250 --> 00:00:01,500\nAn original synthetic caption\n"
        cls.preset = Preset(id="inventory-delivery", name="Folder inventory regression",
                            width=180, height=320, fps=30, duration_seconds=2,
                            min_duration=1, max_duration=3)

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def setUp(self):
        self.case = Path(tempfile.mkdtemp(prefix=self._testMethodName + "-", dir=self.root))
        self.source = self.case / "sources"
        self.source.mkdir()
        self.original = self.source / "clip.mp4"
        shutil.copyfile(self.base, self.original)
        self.original.with_suffix(".srt").write_bytes(self.caption)
        self.source_before = {path.name: identity(path) for path in self.source.iterdir()}

    def tearDown(self):
        self.assertEqual({path.name: identity(path) for path in self.source.iterdir()}, self.source_before)
        shutil.rmtree(self.case)

    def import_one(self, session):
        rows = session.import_folder(self.source, [self.preset],
            {"clip.mp4": {"captions_reviewed": True, "caption_offset_ms": 0}})
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["plan"]["ready"], rows[0]["plan"])
        return rows[0]

    def export_one(self, session):
        self.import_one(session)
        session.approve(); session.run()
        return self.assert_complete(session)

    def assert_complete(self, session):
        row = session.jobs()[0]
        self.assertEqual(row["status"], "complete", row.get("error"))
        output = Path(row["output"])
        probe = json.loads(execute("ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_frames", "-show_entries", "frame=width,height,best_effort_timestamp_time",
            "-of", "json", str(output)))
        self.assertEqual(len(probe["frames"]), 60)
        self.assertEqual({(frame["width"], frame["height"]) for frame in probe["frames"]}, {(180, 320)})
        self.assertEqual(output.with_suffix(".srt").read_bytes(), self.caption)
        return row

    def assert_current_only_zip(self, session, foreign_paths=()):
        row = session.jobs()[0]
        output = Path(row["output"])
        current_before = {str(path): identity(path) for path in (output, output.with_suffix(".srt"))}
        with self.assertRaises(EncoderError):
            session.package_zip()
        archive_path = session.package_zip(current_outputs_only=True)
        with zipfile.ZipFile(archive_path) as archive:
            self.assertEqual(set(archive.namelist()), {"manifest.json", row["output_relative"],
                str(Path(row["output_relative"]).with_suffix(".srt"))})
            self.assertIsNone(archive.testzip())
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["package_scope"], "current_verified_outputs")
            self.assertTrue(manifest["items_ok"])
            self.assertFalse(manifest["folder_ready"])
            for relative in foreign_paths:
                self.assertIn(relative, json.dumps(manifest["excluded_inventory"]))
                self.assertNotIn(relative, archive.namelist())
            for path in (output, output.with_suffix(".srt")):
                relative = path.relative_to(session.delivery_dir).as_posix()
                self.assertEqual(hashlib.sha256(archive.read(relative)).hexdigest(),
                                 hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual({str(path): identity(path) for path in (output, output.with_suffix(".srt"))},
                         current_before)
        self.assertEqual(session.jobs()[0]["status"], "complete")

    def assert_dirty_folder(self, session, expected_paths, sentinels, *, classification=None):
        before = {str(path): identity(path) for path in sentinels}
        result = session.verify_delivery()
        self.assertTrue(result["items_ok"], result)
        self.assertFalse(result["folder_ready"], result)
        self.assertFalse(result["ok"], result)
        inventory_text = json.dumps(result["inventory"])
        for relative in expected_paths:
            self.assertIn(relative, inventory_text)
        if classification:
            self.assertIn(classification, inventory_text)
        self.assertEqual(session.jobs()[0]["status"], "complete")
        self.assert_current_only_zip(session, expected_paths if classification != "receipt_missing" else ())
        self.assertEqual({str(path): identity(path) for path in sentinels}, before)

    def test_clean_folder_passes_and_current_media_remains_independently_valid(self):
        with EncoderSession(self.case / "project") as session:
            row = self.export_one(session)
            result = session.verify_delivery()
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["items_ok"], result)
            self.assertTrue(result["folder_ready"], result)
            with zipfile.ZipFile(session.package_zip()) as archive:
                self.assertEqual(len(archive.namelist()), 3)
                self.assertEqual(hashlib.sha256(archive.read(row["output_relative"])).hexdigest(),
                                 row["output_sha256"])

    def test_unlisted_wrong_geometry_mp4_blocks_folder_but_can_be_explicitly_excluded(self):
        with EncoderSession(self.case / "project") as session:
            self.export_one(session)
            foreign = session.delivery_dir / "unlisted-foreign.mp4"
            shutil.copyfile(self.base, foreign)
            self.assert_dirty_folder(session, [foreign.name], [foreign], classification="unlisted")

    def test_unlisted_out_of_bounds_caption_blocks_folder_without_changing_its_bytes(self):
        with EncoderSession(self.case / "project") as session:
            self.export_one(session)
            foreign = session.delivery_dir / "unlisted-foreign.srt"
            foreign.write_bytes(b"1\n00:10:00,000 --> 00:10:01,000\nUnlisted caption\n")
            self.assert_dirty_folder(session, [foreign.name], [foreign], classification="unlisted")

    def test_foreign_file_and_directory_symlinks_are_listed_and_never_packaged(self):
        for directory in (False, True):
            with self.subTest(directory=directory):
                with EncoderSession(self.case / ("project-directory" if directory else "project-file")) as session:
                    self.export_one(session)
                    outside = self.case / ("outside-directory" if directory else "outside-file")
                    outside.mkdir()
                    target = outside / "keep.mp4"
                    shutil.copyfile(self.base, target)
                    target.with_suffix(".srt").write_bytes(self.caption)
                    link = session.delivery_dir / ("foreign-folder" if directory else "foreign.mp4")
                    link.symlink_to(outside if directory else target, target_is_directory=directory)
                    self.assert_dirty_folder(session, [link.name], [link, target, target.with_suffix(".srt")],
                                             classification="symlink")

    def test_current_output_receipt_mismatch_is_folder_issue_and_keeps_good_row_complete(self):
        with EncoderSession(self.case / "project") as session:
            row = self.export_one(session)
            receipt = Path(row["output"]).parent / "receipt.json"
            receipt.write_text(json.dumps({"job_id": "unrelated-authored-job", "output_sha256": "0" * 64}) + "\n")
            relative = receipt.relative_to(session.delivery_dir).as_posix()
            self.assert_dirty_folder(session, [relative], [receipt], classification="receipt_mismatch")

    def test_missing_current_receipt_is_explicit_and_saved_receipt_bytes_stay_untouched(self):
        with EncoderSession(self.case / "project") as session:
            row = self.export_one(session)
            receipt = Path(row["output"]).parent / "receipt.json"
            relative = receipt.relative_to(session.delivery_dir).as_posix()
            kept = self.case / "keep-original-receipt.json"
            receipt.rename(kept)
            self.assert_dirty_folder(session, [relative], [kept], classification="receipt_missing")

    def test_retry_keeps_old_output_path_and_lists_it_outside_current_delivery_members(self):
        with EncoderSession(self.case / "project") as session:
            original = self.import_one(session)
            prior = Path(original["output"])
            prior.parent.mkdir(parents=True)
            shutil.copyfile(self.base, prior)
            prior.with_suffix(".srt").write_bytes(self.caption)
            note = prior.parent / "keep-local-note.txt"
            note.write_bytes(b"Keep this exact prior output path, bytes and timestamp.\n")
            before = {str(path): identity(path) for path in (prior, prior.with_suffix(".srt"), note)}
            session.approve(); session.run()
            self.assertEqual(session.jobs()[0]["status"], "failed")
            session.retry(original["id"]); session.run()
            current = self.assert_complete(session)
            self.assertNotEqual(current["output_relative"], original["output_relative"])
            self.assertIn(original["output_relative"], current["retained_prior_outputs"])
            relatives = [path.relative_to(session.delivery_dir).as_posix()
                         for path in (prior, prior.with_suffix(".srt"), note)]
            self.assert_dirty_folder(session, relatives, [prior, prior.with_suffix(".srt"), note],
                                     classification="retained_prior_output")
            self.assertEqual({str(path): identity(path) for path in (prior, prior.with_suffix(".srt"), note)}, before)


if __name__ == "__main__":
    unittest.main()
