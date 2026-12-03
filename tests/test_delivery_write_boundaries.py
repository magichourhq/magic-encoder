"""Real filesystem mutations cannot acquire a false delivery acknowledgment."""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch
import zipfile

import pytest

from magic_encoder import core
from magic_encoder import atomic_manifest

ROOT = next(parent for parent in Path(__file__).resolve().parents
            if (parent / "pyproject.toml").is_file())
pytestmark = pytest.mark.skipif(int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3")) < 3,
                                reason="Checked delivery publication, hours 8–12")


def identity(path):
    info = path.stat()
    return hashlib.sha256(path.read_bytes()).hexdigest(), info.st_mtime_ns


@pytest.fixture
def delivered():
    # Reuse the rights-cleared passing fixture; all inspection, export and
    # checking below are real. RAM storage is optional on other Linux hosts.
    ram = Path("/dev/shm")
    directory = ram if ram.is_dir() and os.access(ram, os.W_OK) else None
    with tempfile.TemporaryDirectory(prefix="magic-encoder-write-boundary-", dir=directory) as temporary:
        base = Path(temporary)
        source = base / "source"
        source.mkdir()
        for suffix in (".mp4", ".srt"):
            shutil.copy2(ROOT / "fixtures/campaign" / ("06_unchanged" + suffix),
                         source / ("clip" + suffix))
        originals = {path: identity(path) for path in source.iterdir()}
        with core.EncoderSession(base / "project") as session:
            rows = session.import_folder(source, [core.Preset()],
                {"clip.mp4": {"captions_reviewed": True, "caption_offset_ms": 0}})
            assert len(rows) == 1 and rows[0]["plan"]["ready"]
            session.approve()
            session.run()
            row = session.jobs()[0]
            assert row["status"] == "complete", row.get("error")
            media = Path(row["output"])
            committed = {path: identity(path) for path in
                         (media, media.with_suffix(".srt"), media.parent / "receipt.json")}
            try:
                yield session, media
            finally:
                assert {path: identity(path) for path in committed} == committed
                assert {path: identity(path) for path in originals} == originals
                assert session.jobs()[0]["status"] == "complete"


def add_foreign_after_actual_receipt(session, foreign, crossed):
    actual_read = session._read_committed_receipt

    def forward(*args, **kwargs):
        receipt = actual_read(*args, **kwargs)
        if not crossed:
            foreign.write_bytes(b"Authored foreign sidecar added during receipt validation.\n")
            crossed.append(identity(foreign))
        return receipt

    return forward


def test_foreign_manifest_replacement_at_atomic_write_is_preserved(delivered):
    session, _ = delivered
    manifest = session.delivery_dir / "manifest.json"
    foreign = b'{"owner":"Authored external delivery note","preserve":true}\n'
    actual_write = core.atomic_json
    crossed = []

    def replace_then_forward(path, data, *args, **kwargs):
        if Path(path) == manifest and not crossed:
            manifest.write_bytes(foreign)
            crossed.append(identity(manifest))
        return actual_write(path, data, *args, **kwargs)

    with patch.object(core, "atomic_json", replace_then_forward):
        with pytest.raises(core.EncoderError):
            session._write_manifest()
    assert crossed, "The actual manifest publication boundary was not crossed"
    assert manifest.read_bytes() == foreign
    assert identity(manifest) == crossed[0]


def test_same_format_manifest_without_project_acknowledgment_is_preserved(delivered):
    session, _ = delivered
    manifest = session.delivery_dir / "manifest.json"
    before = identity(manifest)
    # The actual manifest has the matching application/schema and current
    # media, but that file format cannot substitute for this project's owner.
    with session._mutex, session._db() as database:
        database.execute("DELETE FROM metadata WHERE key IN ('manifest_sha256','manifest_pending_sha256')")
    with pytest.raises(core.EncoderError, match="ownership|acknowledgment"):
        session._write_manifest()
    assert identity(manifest) == before


def test_foreign_path_added_during_receipt_check_is_in_fresh_inventory(delivered):
    session, _ = delivered
    foreign = session.delivery_dir / "late-foreign.srt"
    crossed = []
    with patch.object(session, "_read_committed_receipt",
                      add_foreign_after_actual_receipt(session, foreign, crossed)):
        result = session.verify_delivery()
    assert crossed, "The actual receipt validator was not called"
    assert result["items_ok"], result
    assert not result["folder_ready"], result
    assert not result["ok"], result
    entry = next(item for item in result["inventory"]["entries"] if item["path"] == foreign.name)
    assert entry["blocking"] and entry["classification"] == "unlisted"
    assert identity(foreign) == crossed[0]


def test_foreign_path_added_during_receipt_check_blocks_whole_folder_zip(delivered):
    session, _ = delivered
    foreign = session.delivery_dir / "late-foreign.srt"
    crossed = []
    before = set(session.project_dir.glob("delivery*.zip"))
    with patch.object(session, "_read_committed_receipt",
                      add_foreign_after_actual_receipt(session, foreign, crossed)):
        with pytest.raises(core.EncoderError):
            session.package_zip()
    assert crossed, "The actual receipt validator was not called"
    assert identity(foreign) == crossed[0]
    assert set(session.project_dir.glob("delivery*.zip")) == before
    assert not list(session.project_dir.glob(".delivery-*.zip"))


@pytest.mark.parametrize("current_only", [False, True], ids=["whole-folder", "explicit-subset"])
def test_path_added_during_actual_zip_write_prevents_stale_publication(delivered, current_only):
    session, media = delivered
    if current_only:
        (session.delivery_dir / "already-excluded.txt").write_bytes(b"Known excluded delivery note.\n")
    prior = session.package_zip(current_outputs_only=current_only)
    published = {path: identity(path) for path in session.project_dir.glob("delivery*.zip")}
    foreign = session.delivery_dir / "added-during-zip.srt"
    actual_write = zipfile.ZipFile.write
    crossed = []

    def write_then_add(archive, filename, arcname=None, *args, **kwargs):
        result = actual_write(archive, filename, arcname, *args, **kwargs)
        if Path(filename) == media and not crossed:
            foreign.write_bytes(b"Authored foreign sidecar added after a real ZIP media write.\n")
            crossed.append(identity(foreign))
        return result

    with patch.object(zipfile.ZipFile, "write", write_then_add):
        with pytest.raises(core.EncoderError):
            session.package_zip(current_outputs_only=current_only)
    assert crossed, "No actual ZIP media member was written before the mutation"
    assert identity(foreign) == crossed[0]
    assert {path: identity(path) for path in session.project_dir.glob("delivery*.zip")} == published
    assert prior in published
    assert not list(session.project_dir.glob(".delivery-*.zip"))


def test_changed_excluded_file_during_zip_write_prevents_stale_exclusions(delivered):
    session, media = delivered
    foreign = session.delivery_dir / "already-excluded.txt"
    foreign.write_bytes(b"Known excluded delivery note before packaging.\n")
    prior = session.package_zip(current_outputs_only=True)
    published = {path: identity(path) for path in session.project_dir.glob("delivery*.zip")}
    actual_write = zipfile.ZipFile.write
    crossed = []

    def write_then_change(archive, filename, arcname=None, *args, **kwargs):
        result = actual_write(archive, filename, arcname, *args, **kwargs)
        if Path(filename) == media and not crossed:
            foreign.write_bytes(b"Authored concurrent revision of that same excluded delivery note.\n")
            crossed.append(identity(foreign))
        return result

    with patch.object(zipfile.ZipFile, "write", write_then_change):
        with pytest.raises(core.EncoderError):
            session.package_zip(current_outputs_only=True)
    assert crossed, "No actual ZIP media member was written before the mutation"
    assert identity(foreign) == crossed[0]
    assert {path: identity(path) for path in session.project_dir.glob("delivery*.zip")} == published
    assert prior in published
    assert not list(session.project_dir.glob(".delivery-*.zip"))


@pytest.mark.parametrize("after_failure", [False, True], ids=["before-publication", "failure-finally"])
def test_replaced_public_zip_temporary_is_retained_without_publication(delivered, after_failure):
    session, media = delivered
    prior = session.package_zip()
    published = {path: identity(path) for path in session.project_dir.glob("delivery*.zip")}
    actual_retain = atomic_manifest.retain_temporary
    actual_write = zipfile.ZipFile.write
    crossed, retained, interrupted = [], [], []

    def replace_then_retain(path, history, *args, **kwargs):
        if Path(path).suffix == ".zip" and Path(path).parent == session.project_dir and not crossed:
            staged = session.project_dir.parent / "incoming-foreign.zip"
            staged.write_bytes(b"Authored foreign ZIP temporary replacement; preserve exact bytes.\n")
            os.replace(staged, path)
            crossed.append(identity(path))
            saved = actual_retain(path, history, *args, **kwargs)
            retained.append(Path(saved))
            return saved
        return actual_retain(path, history, *args, **kwargs)

    def write_then_fail(archive, filename, arcname=None, *args, **kwargs):
        result = actual_write(archive, filename, arcname, *args, **kwargs)
        if after_failure and Path(filename) == media and not interrupted:
            interrupted.append(arcname)
            raise OSError("Authored interruption after actual ZIP media write")
        return result

    with patch.object(atomic_manifest, "retain_temporary", replace_then_retain), \
         patch.object(zipfile.ZipFile, "write", write_then_fail):
        with pytest.raises(core.EncoderError):
            session.package_zip()
    assert crossed and retained
    assert identity(retained[0]) == crossed[0]
    assert bool(interrupted) == after_failure
    assert {path: identity(path) for path in session.project_dir.glob("delivery*.zip")} == published
    assert prior in published
    assert not list(session.project_dir.glob(".delivery-*.zip"))
