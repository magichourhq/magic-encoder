"""Real bytes changed between an early hash and actual full output inspection."""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from magic_encoder.core import EncoderSession, Preset

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "pyproject.toml").is_file())
PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def identity(path):
    info = path.stat()
    return hashlib.sha256(path.read_bytes()).hexdigest(), info.st_mtime_ns


@unittest.skipUnless(PHASE >= 3, "Fresh committed-byte identity, hours 8–12")
class FreshCheckByteIdentityTests(unittest.TestCase):
    def exercise_change(self, kind):
        with tempfile.TemporaryDirectory(prefix="magic-encoder-fresh-identity-") as folder:
            base = Path(folder)
            source = base / "sources"
            source.mkdir()
            for stem in ("00-neighbor", "01-target"):
                for suffix in (".mp4", ".srt"):
                    shutil.copyfile(ROOT / "fixtures/campaign" / ("06_unchanged" + suffix),
                                    source / (stem + suffix))
            original_inputs = {p.name: identity(p) for p in source.iterdir()}
            with EncoderSession(base / "project") as session:
                session.import_folder(source, [Preset()])
                session.approve()
                session.run()
                rows = session.jobs()
                self.assertTrue(all(j["status"] == "complete" for j in rows), rows)
                neighbor, target = rows
                media = Path(target["output"])
                changed = media if kind == "media" else media.with_suffix(".srt")
                previous = changed.read_bytes()
                expected = target["output_sha256"] if kind == "media" else target["caption_sha256"]
                neighbor_media = Path(neighbor["output"])
                kept = (neighbor_media, neighbor_media.with_suffix(".srt"), neighbor_media.parent / "receipt.json")
                neighbor_before = {p: identity(p) for p in kept}
                altered = previous + b"\nAuthored trailing bytes for a real fresh-check race.\n"
                if kind == "caption":
                    altered = previous.replace(b"\r\n", b"\n")
                    if altered == previous:
                        altered = previous.replace(b"\n", b"\r\n")
                self.assertNotEqual(altered, previous)
                real_check = session._check_output
                crossed = []

                def change_after_early_hash(output, job, **kwargs):
                    if job["id"] == target["id"] and not crossed:
                        self.assertEqual(identity(changed)[0], expected)
                        changed.write_bytes(altered)
                        crossed.append(identity(changed))
                    return real_check(output, job, **kwargs)

                session._check_output = change_after_early_hash
                result = session.verify_delivery()
                self.assertTrue(crossed, "The actual inspection barrier was not crossed")
                self.assertFalse(result["ok"], "Fresh checking accepted bytes different from the committed hash")
                self.assertFalse(result["items_ok"], result)
                checked = {j["id"]: j for j in session.jobs()}
                self.assertEqual(checked[target["id"]]["status"], "failed")
                self.assertFalse(checked[target["id"]]["verification"]["ok"])
                self.assertEqual(checked[neighbor["id"]]["status"], "complete")
                self.assertEqual({p: identity(p) for p in kept}, neighbor_before)
                self.assertEqual(identity(changed), crossed[0], "The app altered the retained changed artifact")
                self.assertEqual({p.name: identity(p) for p in source.iterdir()}, original_inputs)
                failures = next(r for r in result["results"] if r["job_id"] == target["id"])["failures"]
                self.assertTrue(any("hash" in message.lower() or "changed" in message.lower() for message in failures), failures)

    def test_media_changed_after_early_hash_fails_only_affected_current_item(self):
        self.exercise_change("media")

    def test_caption_byte_change_after_early_hash_is_not_hidden_by_equal_cues(self):
        self.exercise_change("caption")

    def test_current_output_parent_symlink_isolated_without_reading_its_target(self):
        with tempfile.TemporaryDirectory(prefix="magic-encoder-fresh-symlink-") as folder:
            base = Path(folder)
            source = base / "sources"
            source.mkdir()
            for stem in ("00-neighbor", "01-target"):
                for suffix in (".mp4", ".srt"):
                    shutil.copyfile(ROOT / "fixtures/campaign" / ("06_unchanged" + suffix),
                                    source / (stem + suffix))
            originals = {p.name: identity(p) for p in source.iterdir()}
            with EncoderSession(base / "project") as session:
                session.import_folder(source, [Preset()])
                session.approve()
                session.run()
                neighbor, target = session.jobs()
                self.assertEqual([neighbor["status"], target["status"]], ["complete", "complete"])
                neighbor_media = Path(neighbor["output"])
                kept = (neighbor_media, neighbor_media.with_suffix(".srt"), neighbor_media.parent / "receipt.json")
                neighbor_before = {p: identity(p) for p in kept}
                media = Path(target["output"])
                detached = base / "detached-committed-files"
                media.parent.rename(detached)
                external_before = {p.name: identity(p) for p in detached.iterdir()}
                media.parent.symlink_to(detached, target_is_directory=True)
                real_check = session._check_output

                def reject_followed_target(output, job, **kwargs):
                    self.assertNotEqual(Path(output).parent, media.parent, "A symbolic output parent was followed")
                    return real_check(output, job, **kwargs)

                session._check_output = reject_followed_target
                result = session.verify_delivery()
                self.assertFalse(result["ok"])
                self.assertFalse(result["items_ok"])
                rows = {j["id"]: j for j in session.jobs()}
                self.assertEqual(rows[neighbor["id"]]["status"], "complete")
                self.assertEqual(rows[target["id"]]["status"], "failed")
                self.assertFalse(rows[target["id"]]["verification"]["ok"])
                self.assertEqual({p: identity(p) for p in kept}, neighbor_before)
                self.assertEqual({p.name: identity(p) for p in detached.iterdir()}, external_before)
                self.assertEqual({p.name: identity(p) for p in source.iterdir()}, originals)
                self.assertTrue(media.parent.is_symlink())
                session.retry(target["id"])
                replacement = next(j for j in session.jobs() if j["id"] == target["id"])
                self.assertNotEqual(replacement["output_relative"], target["output_relative"])
                self.assertIn(target["output_relative"], replacement["retained_prior_outputs"])
                session.run()
                replacement = next(j for j in session.jobs() if j["id"] == target["id"])
                self.assertEqual(replacement["status"], "complete", replacement.get("error"))
                self.assertFalse(Path(replacement["output"]).parent.is_symlink())
                self.assertEqual({p: identity(p) for p in kept}, neighbor_before)
                self.assertEqual({p.name: identity(p) for p in detached.iterdir()}, external_before)
                self.assertTrue(media.parent.is_symlink())
                checked = session.verify_delivery()
                self.assertTrue(checked["items_ok"], checked)
                self.assertFalse(checked["folder_ready"], checked)


if __name__ == "__main__":
    unittest.main()
