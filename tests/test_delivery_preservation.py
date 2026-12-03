"""User-owned delivery files and completed archives must survive local work."""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from magic_encoder.core import EncoderError, EncoderSession, Preset

ROOT = Path(__file__).resolve().parents[1]
PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


class DeliveryPreservationTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-preservation-")
        self.base = Path(self.workspace.name)
        self.source = self.base / "sources"
        self.source.mkdir()
        for suffix in (".mp4", ".srt"):
            shutil.copyfile(ROOT / "fixtures" / "campaign" / ("06_unchanged" + suffix),
                            self.source / ("clip" + suffix))
        self.project = self.base / "project"
        self.sentinel = b'{"owner":"another local workflow","keep":"original manifest bytes"}\n'

    def tearDown(self):
        self.workspace.cleanup()

    def export_one(self, session):
        session.import_folder(self.source, [Preset()])
        session.approve()
        session.run()
        job = session.jobs()[0]
        self.assertEqual(job["status"], "complete", job)
        return Path(job["output"])

    def test_new_project_refuses_existing_unowned_manifest_without_overwriting_it(self):
        manifest = self.project / "delivery" / "manifest.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes(self.sentinel)
        with self.assertRaises(EncoderError):
            with EncoderSession(self.project):
                self.fail("An unowned delivery manifest was accepted as a new project")
        self.assertEqual(manifest.read_bytes(), self.sentinel)

    def test_fresh_check_refuses_external_manifest_replacement_and_preserves_media(self):
        with EncoderSession(self.project) as session:
            output = self.export_one(session)
            media_hash = hashlib.sha256(output.read_bytes()).hexdigest()
            manifest = self.project / "delivery" / "manifest.json"
            replacement = manifest.with_suffix(".new")
            replacement.write_bytes(self.sentinel)
            replacement.replace(manifest)
            with self.assertRaises(EncoderError):
                session.verify_delivery()
            self.assertEqual(manifest.read_bytes(), self.sentinel)
            self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), media_hash)

    def test_external_manifest_replacement_is_still_guarded_after_reopen(self):
        with EncoderSession(self.project) as session:
            output = self.export_one(session)
            media_hash = hashlib.sha256(output.read_bytes()).hexdigest()
        manifest = self.project / "delivery" / "manifest.json"
        manifest.write_bytes(self.sentinel)
        rejected = False
        try:
            with EncoderSession(self.project) as reopened:
                try:
                    reopened.run()
                except EncoderError:
                    rejected = True
        except EncoderError:
            rejected = True
        self.assertTrue(rejected, "Reopening lost the record of the app-owned manifest")
        self.assertEqual(manifest.read_bytes(), self.sentinel)
        self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), media_hash)

    @unittest.skipUnless(PHASE >= 3, "Delivery ZIP preservation, hours 8–12")
    def test_zip_keeps_unowned_filename_and_each_prior_successful_archive(self):
        with EncoderSession(self.project) as session:
            self.export_one(session)
            existing = self.project / "delivery.zip"
            original = b"An authored user-owned ZIP sentinel. Preserve every byte.\n"
            existing.write_bytes(original)
            first = session.package_zip()
            self.assertEqual(existing.read_bytes(), original)
            self.assertNotEqual(first, existing)
            first_hash = hashlib.sha256(first.read_bytes()).hexdigest()
            second = session.package_zip()
            self.assertNotEqual(first, second)
            self.assertEqual(hashlib.sha256(first.read_bytes()).hexdigest(), first_hash)
            self.assertEqual(existing.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
