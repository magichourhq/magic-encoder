"""Write-time byte mutations must never publish a falsely checked archive."""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import pytest
from unittest.mock import patch
import zipfile

from magic_encoder.core import EncoderError, EncoderSession, Preset

ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "pyproject.toml").is_file())


def identity(path):
    return (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)


@pytest.mark.parametrize("member", ("media", "caption", "manifest"))
def test_write_time_mutations_cannot_publish_an_archive_or_replace_prior_zip(member):
    with tempfile.TemporaryDirectory(prefix="magic-encoder-zip-byte-") as temporary:
        base = Path(temporary)
        source = base / "source"
        source.mkdir()
        for suffix in (".mp4", ".srt"):
            shutil.copy2(ROOT / "fixtures/campaign" / ("06_unchanged" + suffix), source / ("clip" + suffix))
        source_before = {p.name: identity(p) for p in source.iterdir()}
        with EncoderSession(base / "project") as session:
            session.import_folder(source, [Preset()])
            session.approve()
            session.run()
            job, = session.jobs()
            assert job["status"] == "complete", job.get("error")
            media = Path(job["output"])
            prior = session.package_zip()
            prior_before = identity(prior)
            paths_before = set(session.project_dir.glob("*.zip"))
            target = {"media": media, "caption": media.with_suffix(".srt"),
                      "manifest": session.delivery_dir / "manifest.json"}[member]
            actual_write = zipfile.ZipFile.write
            changed = []

            def mutation(archive, filename, arcname=None, *args, **kwargs):
                if Path(filename) == target:
                    saved = target.read_bytes()
                    stamp = target.stat().st_mtime_ns
                    target.write_bytes(saved + b"\nAUTHORED ZIP WRITE-TIME MUTATION\n")
                    changed.append((saved, stamp))
                return actual_write(archive, filename, arcname, *args, **kwargs)

            try:
                with patch.object(zipfile.ZipFile, "write", mutation):
                    with pytest.raises(EncoderError):
                        session.package_zip()
                assert len(changed) == 1, "The actual ZIP write was not observed"
                assert identity(prior) == prior_before
                assert set(session.project_dir.glob("*.zip")) == paths_before
                assert not list(session.project_dir.glob(".delivery-*.zip"))
                assert session.jobs()[0]["status"] == "complete"
            finally:
                if changed:
                    saved, stamp = changed[-1]
                    target.write_bytes(saved)
                    os.utime(target, ns=(target.stat().st_atime_ns, stamp))
            assert {p.name: identity(p) for p in source.iterdir()} == source_before
