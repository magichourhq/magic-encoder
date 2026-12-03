"""Real delivery packaging must preserve occupied names and failed attempts."""
import hashlib
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch
import zipfile

import pytest

from magic_encoder.core import EncoderError, EncoderSession, Preset

ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "pyproject.toml").is_file())


def identity(path):
    info = path.stat()
    return hashlib.sha256(path.read_bytes()).hexdigest(), info.st_mtime_ns


def make_session(base):
    source = base / "source"; source.mkdir()
    for suffix in (".mp4", ".srt"):
        shutil.copy2(ROOT / "fixtures/campaign" / ("06_unchanged" + suffix), source / ("clip" + suffix))
    session = EncoderSession(base / "project")
    session.import_folder(source, [Preset()]); session.approve(); session.run()
    assert session.jobs()[0]["status"] == "complete"
    return session


def test_zip_name_symlink_is_occupied_and_target_is_preserved():
    with tempfile.TemporaryDirectory(prefix="magic-encoder-zip-symlink-") as temporary:
        base = Path(temporary)
        with make_session(base) as session:
            outside = base / "outside-keep.zip"
            outside.write_bytes(b"Authored outside bytes remain unchanged.\n")
            before = identity(outside)
            link = session.project_dir / "delivery.zip"
            link.symlink_to(outside)
            link_before = (link.readlink(), link.lstat().st_mtime_ns)
            first = session.package_zip()
            assert first.name == "delivery-2.zip"
            assert identity(outside) == before
            assert link.is_symlink() and (link.readlink(), link.lstat().st_mtime_ns) == link_before
            with zipfile.ZipFile(first) as archive:
                assert archive.testzip() is None


def test_partial_real_zip_write_preserves_foreign_temp_and_successful_archive():
    with tempfile.TemporaryDirectory(prefix="magic-encoder-zip-partial-") as temporary:
        base = Path(temporary)
        with make_session(base) as session:
            prior = session.package_zip()
            prior_before = identity(prior)
            foreign_temp = session.project_dir / ".delivery-foreign-owner.zip"
            foreign_temp.write_bytes(b"Foreign incomplete archive. Do not remove.\n")
            foreign_before = identity(foreign_temp)
            jobs = session.jobs()
            media = Path(jobs[0]["output"])
            outputs_before = {path: identity(path) for path in (media, media.with_suffix(".srt"), media.parent / "receipt.json")}
            before_names = set(session.project_dir.iterdir())
            actual_write = zipfile.ZipFile.write
            written = []

            def fail_after_actual_member(archive, filename, arcname=None, *args, **kwargs):
                actual_write(archive, filename, arcname, *args, **kwargs)
                written.append(arcname)
                if Path(filename) == media:
                    raise OSError("Authored interruption after actual ZIP member write")

            with patch.object(zipfile.ZipFile, "write", fail_after_actual_member):
                with pytest.raises(EncoderError):
                    session.package_zip()
            assert jobs[0]["output_relative"] in written
            assert set(session.project_dir.iterdir()) == before_names
            assert identity(prior) == prior_before
            assert identity(foreign_temp) == foreign_before
            assert {path: identity(path) for path in outputs_before} == outputs_before
            retry = session.package_zip()
            assert retry != prior and identity(prior) == prior_before
            with zipfile.ZipFile(retry) as archive:
                assert archive.testzip() is None
