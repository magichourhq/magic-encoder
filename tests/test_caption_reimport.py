"""Caption filename changes must retain valid queue intent and real checks."""
import copy
import hashlib
from pathlib import Path
import shutil
import tempfile
import unittest

from magic_encoder.core import EncoderSession, Preset

ROOT = Path(__file__).resolve().parents[1]


def identity(path):
    path = Path(path)
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns, path.stat().st_size


class CaptionReimportTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-caption-reimport-")
        self.base = Path(self.workspace.name)

    def tearDown(self):
        self.workspace.cleanup()

    def sources(self, directory, names):
        source = directory / "sources"
        source.mkdir(parents=True)
        for name in names:
            for suffix in (".mp4", ".srt"):
                shutil.copy2(ROOT / "fixtures/campaign" / ("06_unchanged" + suffix), source / (name + suffix))
        return source

    def assert_only_caption_path_refreshed(self, before, after, caption):
        expected = copy.deepcopy(before)
        expected["caption_path"] = str(caption)
        expected["updated_at"] = after["updated_at"]
        self.assertEqual(after, expected)

    def assert_source_identities(self, source, identities):
        self.assertEqual({p.name: identity(p) for p in source.iterdir()}, identities)

    def test_pending_approved_rename_exports_in_place_while_completed_row_stays_immutable(self):
        source = self.sources(self.base, ["a_complete", "b_pending"])
        project = self.base / "project"
        with EncoderSession(project) as session:
            imported = {j["source_name"]: j for j in session.import_folder(source, [Preset()])}
            complete_id = imported["a_complete.mp4"]["id"]
            pending_id = imported["b_pending.mp4"]["id"]
            self.assertEqual(session.approve(complete_id), 1)
            session.run()
            complete = next(j for j in session.jobs() if j["id"] == complete_id)
            self.assertEqual(complete["status"], "complete", complete.get("error"))
            prior = {p: identity(p) for p in Path(complete["output"]).parent.iterdir()}
            self.assertEqual(session.approve(pending_id), 1)
            pending = next(j for j in session.jobs() if j["id"] == pending_id)
            before_source = {p.name: identity(p) for p in source.iterdir()}
            for name in ("a_complete", "b_pending"):
                (source / (name + ".srt")).rename(source / (name + ".SRT"))
            expected_source = {name[:-4] + ".SRT" if name.endswith(".srt") else name: value
                               for name, value in before_source.items()}
            reimported = {j["id"]: j for j in session.import_folder(source, [Preset()])}
            self.assertEqual(set(reimported), {complete_id, pending_id})
            self.assertEqual(len(session.jobs()), 2)
            self.assertEqual(reimported[complete_id], complete)
            self.assert_only_caption_path_refreshed(pending, reimported[pending_id], source / "b_pending.SRT")
            self.assert_source_identities(source, expected_source)

        # Verify the refreshed filename and original approval survive persistence.
        with EncoderSession(project) as session:
            pending = next(j for j in session.jobs() if j["id"] == pending_id)
            self.assertTrue(pending["approved"])
            self.assertEqual(pending["caption_path"], str(source / "b_pending.SRT"))
            session.run()
            jobs = {j["id"]: j for j in session.jobs()}
            self.assertEqual(jobs[complete_id], complete)
            final = jobs[pending_id]
            self.assertEqual(final["status"], "complete", final.get("error"))
            self.assertEqual(Path(final["output"]).read_bytes(), (source / "b_pending.mp4").read_bytes())
            self.assertEqual(Path(final["output"]).with_suffix(".srt").read_bytes(),
                             (source / "b_pending.SRT").read_bytes())
            self.assertTrue(session.verify_delivery()["ok"])
            self.assertEqual({p: identity(p) for p in prior}, prior)
            self.assert_source_identities(source, expected_source)

    def test_cancelled_and_failed_rows_refresh_path_without_changing_status_or_saved_approval(self):
        for state in ("cancelled", "failed"):
            with self.subTest(state=state):
                directory = self.base / state
                source = self.sources(directory, ["clip"])
                with EncoderSession(directory / "project") as session:
                    job = session.import_folder(source, [Preset()])[0]
                    self.assertEqual(session.approve(job["id"]), 1)
                    if state == "cancelled":
                        session.cancel(job["id"])
                    (source / "clip.srt").rename(source / "clip.SRT")
                    source_before = {p.name: identity(p) for p in source.iterdir()}
                    if state == "failed":
                        session.run()
                    before = session.jobs()[0]
                    self.assertEqual(before["status"], state)
                    returned = session.import_folder(source, [Preset()])[0]
                    self.assertEqual(len(session.jobs()), 1)
                    self.assert_only_caption_path_refreshed(before, returned, source / "clip.SRT")
                    session.retry(returned["id"])
                    session.run()
                    final = session.jobs()[0]
                    self.assertEqual(final["id"], job["id"])
                    self.assertEqual(final["status"], "complete", final.get("error"))
                    self.assertEqual(Path(final["output"]).with_suffix(".srt").read_bytes(),
                                     (source / "clip.SRT").read_bytes())
                    self.assert_source_identities(source, source_before)

    def test_missing_ambiguous_and_symlink_sidecars_do_not_inherit_approval_or_refresh_old_row(self):
        for mode in ("missing", "ambiguous", "symlink"):
            with self.subTest(mode=mode):
                directory = self.base / mode
                source = self.sources(directory, ["clip"])
                with EncoderSession(directory / "project") as session:
                    first = session.import_folder(source, [Preset()])[0]
                    self.assertEqual(session.approve(first["id"]), 1)
                    original = session.jobs()[0]
                    if mode == "ambiguous":
                        shutil.copy2(source / "clip.srt", source / "clip.SRT")
                    else:
                        retained = directory / "retained-caption.srt"
                        (source / "clip.srt").rename(retained)
                        if mode == "symlink":
                            (source / "clip.SRT").symlink_to(retained)
                    returned = session.import_folder(source, [Preset()])[0]
                    self.assertNotEqual(returned["id"], first["id"])
                    self.assertEqual(returned["status"], "blocked")
                    self.assertFalse(returned["plan"]["ready"])
                    self.assertFalse(returned["approved"])
                    self.assertNotIn("approval_fingerprint", returned)
                    self.assertEqual(session.approve(returned["id"]), 0)
                    self.assertEqual(next(j for j in session.jobs() if j["id"] == first["id"]), original)
                    self.assertFalse(Path(returned["output"]).exists())

    def test_caption_changed_after_filename_refresh_is_rejected_before_delivery(self):
        source = self.sources(self.base, ["clip"])
        with EncoderSession(self.base / "project") as session:
            first = session.import_folder(source, [Preset()])[0]
            session.approve(first["id"])
            (source / "clip.srt").rename(source / "clip.SRT")
            refreshed = session.import_folder(source, [Preset()])[0]
            self.assertEqual(refreshed["id"], first["id"])
            self.assertEqual(refreshed["caption_path"], str(source / "clip.SRT"))
            caption = source / "clip.SRT"
            caption.write_bytes(caption.read_bytes().replace(b"BLUE PANEL", b"UNAPPROVED BLUE PANEL"))
            changed_identity = identity(caption)
            media_identity = identity(source / "clip.mp4")
            session.run()
            final = session.jobs()[0]
            self.assertEqual(final["status"], "failed")
            self.assertIn("Caption sidecar changed", final["error"])
            self.assertFalse(Path(final["output"]).exists())
            self.assertEqual(identity(caption), changed_identity)
            self.assertEqual(identity(source / "clip.mp4"), media_identity)
