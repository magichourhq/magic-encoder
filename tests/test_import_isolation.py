"""A bad local source or caption must not discard the rest of a real batch."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest

from magic_encoder.core import EncoderError, EncoderSession, Preset

ROOT = Path(__file__).resolve().parents[1]


class ImportIsolationTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-import-isolation-")
        self.base = Path(self.workspace.name)
        self.source = self.base / "sources"
        self.source.mkdir()
        for name in ("a_bad", "b_good"):
            for suffix in (".mp4", ".srt"):
                shutil.copyfile(ROOT / "fixtures" / "campaign" / ("06_unchanged" + suffix),
                                self.source / (name + suffix))
        self.protected = None

    def tearDown(self):
        if self.protected:
            self.protected.chmod(0o644)
        self.workspace.cleanup()

    def assert_bad_row_isolated(self):
        with EncoderSession(self.base / "project") as session:
            rows = session.import_folder(self.source, [Preset()])
            by_name = {row["source_name"]: row for row in rows}
            self.assertEqual(set(by_name), {"a_bad.mp4", "b_good.mp4"})
            self.assertEqual(by_name["a_bad.mp4"]["status"], "blocked")
            self.assertTrue(any(issue["severity"] == "blocker" for issue in by_name["a_bad.mp4"]["plan"]["issues"]))
            self.assertEqual(by_name["b_good.mp4"]["status"], "pending")
            self.assertEqual(len(session.jobs()), 2)

    def test_unreadable_media_becomes_blocker_and_next_source_is_imported(self):
        self.protected = self.source / "a_bad.mp4"
        self.protected.chmod(0)
        try:
            self.protected.open("rb").close()
        except PermissionError:
            pass
        else:
            self.skipTest("This user bypasses mode000, so unreadability was not exercised")
        self.assert_bad_row_isolated()

    def test_unreadable_sidecar_becomes_blocker_and_next_source_is_imported(self):
        self.protected = self.source / "a_bad.srt"
        self.protected.chmod(0)
        try:
            self.protected.open("rb").close()
        except PermissionError:
            pass
        else:
            self.skipTest("This user bypasses mode000, so unreadability was not exercised")
        self.assert_bad_row_isolated()

    def test_symlink_sidecar_becomes_blocker_and_next_source_is_imported(self):
        outside = self.base / "unapproved-external-sidecar.srt"
        (self.source / "a_bad.srt").rename(outside)
        try:
            (self.source / "a_bad.srt").symlink_to(outside)
        except OSError as exc:
            self.skipTest(f"This host cannot create symbolic links: {exc}")
        self.assert_bad_row_isolated()

    def test_cli_inspection_reports_unreadable_media_and_continues_to_next_source(self):
        self.protected = self.source / "a_bad.mp4"
        self.protected.chmod(0)
        try:
            self.protected.open("rb").close()
        except PermissionError:
            pass
        else:
            self.skipTest("This user bypasses mode000, so unreadability was not exercised")
        result = subprocess.run([sys.executable, "-m", "magic_encoder", "inspect", str(self.source), "--json"],
                                cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        by_name = {row["source"]: row for row in payload.get("files", [])}
        self.assertEqual(set(by_name), {"a_bad.mp4", "b_good.mp4"}, payload)
        self.assertTrue(by_name["a_bad.mp4"].get("error"))
        self.assertIn("inspection", by_name["b_good.mp4"])

    def test_inaccessible_visible_subfolder_prevents_false_complete_folder_import(self):
        locked = self.source / "locked-campaign-assets"
        locked.mkdir()
        shutil.copyfile(self.source / "a_bad.mp4", locked / "unseen.mp4")
        locked.chmod(0)
        try:
            try:
                list(locked.iterdir())
            except PermissionError:
                pass
            else:
                self.skipTest("This user bypasses mode000, so unreadability was not exercised")
            with EncoderSession(self.base / "project") as session:
                with self.assertRaises(EncoderError) as caught:
                    session.import_folder(self.source, [Preset()])
                self.assertIn("locked-campaign-assets", str(caught.exception))
                self.assertEqual(session.jobs(), [], "A partial folder must not appear fully imported")
        finally:
            locked.chmod(0o755)

    def test_inaccessible_source_root_is_an_error_instead_of_an_empty_campaign(self):
        self.source.chmod(0)
        try:
            try:
                list(self.source.iterdir())
            except PermissionError:
                pass
            else:
                self.skipTest("This user bypasses mode000, so unreadability was not exercised")
            with EncoderSession(self.base / "project") as session:
                with self.assertRaises(EncoderError):
                    session.import_folder(self.source, [Preset()])
                self.assertEqual(session.jobs(), [])
        finally:
            self.source.chmod(0o755)

    def test_explicitly_excluded_hidden_subfolder_is_not_traversed(self):
        hidden = self.source / ".excluded-assets"
        hidden.mkdir()
        hidden.chmod(0)
        try:
            with EncoderSession(self.base / "project") as session:
                rows = session.import_folder(self.source, [Preset()])
                self.assertEqual({row["source_name"] for row in rows}, {"a_bad.mp4", "b_good.mp4"})
                self.assertEqual({row["status"] for row in rows}, {"pending"})
        finally:
            hidden.chmod(0o755)


if __name__ == "__main__":
    unittest.main()
