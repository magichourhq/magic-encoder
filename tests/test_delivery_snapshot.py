"""Actual queue edits must invalidate the dated whole-folder readiness snapshot."""
from pathlib import Path
import shutil
import tempfile

from magic_encoder.core import EncoderSession, Preset

ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "pyproject.toml").is_file())


def test_folder_snapshot_is_dated_survives_valid_reopen_and_expires_on_queue_change():
    with tempfile.TemporaryDirectory(prefix="magic-encoder-delivery-snapshot-") as temporary:
        base = Path(temporary)
        source = base / "source"; source.mkdir()
        for suffix in (".mp4", ".srt"):
            shutil.copy2(ROOT / "fixtures/campaign" / ("06_unchanged" + suffix), source / ("first" + suffix))
        with EncoderSession(base / "project") as session:
            session.import_folder(source, [Preset()]); session.approve(); session.run()
            assert session.manifest()["all_complete"]
            assert session.manifest()["folder_ready"] is None
            result = session.verify_delivery()
            assert result["ok"] and result["items_ok"] and result["folder_ready"]
            checked_at = result["checked_at"]
            manifest = session.manifest()
            assert manifest["folder_ready"] is True
            assert manifest["checked_at"] == checked_at
            payloads = session.jobs()
        with EncoderSession(base / "project") as session:
            assert session.jobs() == payloads
            assert session.manifest()["checked_at"] == checked_at
            assert session.manifest()["folder_ready"] is True
            for suffix in (".mp4", ".srt"):
                shutil.copy2(source / ("first" + suffix), source / ("second" + suffix))
            session.import_folder(source, [Preset()])
            manifest = session.manifest()
            assert not manifest["all_complete"]
            assert manifest["checked_at"] is None
            assert manifest["items_ok"] is None and manifest["folder_ready"] is None
            session.approve(); session.run()
            assert session.manifest()["all_complete"]
            assert session.manifest()["folder_ready"] is None
            final = session.verify_delivery()
            assert final["folder_ready"]
            assert final["checked_at"] != checked_at
