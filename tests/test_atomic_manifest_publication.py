"""Actual Linux exchanges and create-only captures preserve competing entries."""
import hashlib
import os
from pathlib import Path
import stat
import sys
from unittest.mock import patch

import pytest

from magic_encoder import atomic_manifest as publication
from magic_encoder import core

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux") or
    int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3")) < 3,
    reason="Linux checked manifest publication, hours 8–12")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def identity(path):
    info = path.lstat()
    payload = os.readlink(path) if stat.S_ISLNK(info.st_mode) else path.read_bytes()
    return payload, info.st_mtime_ns


def prepare(tmp_path):
    delivery = tmp_path / "delivery"
    delivery.mkdir()
    history = tmp_path / "state/.magic-encoder/manifest-history"
    history.mkdir(parents=True)
    temporary = delivery / "manifest.json.tmp-authored"
    prepared = b'{"new":"prepared Magic manifest"}\n'
    temporary.write_bytes(prepared)
    with temporary.open("rb") as stream:
        os.fsync(stream.fileno())
    info = temporary.stat()
    return temporary, delivery / "manifest.json", history, prepared, (info.st_dev, info.st_ino)


def publish(temporary, destination, history, prepared, inode, expected):
    return publication.publish_manifest(temporary, destination, expected, inode, digest(prepared),
                                        history_directory=history)


def test_normal_create_and_acknowledged_replacement_retain_previous_manifest(tmp_path):
    temporary, destination, history, prepared, inode = prepare(tmp_path)
    publish(temporary, destination, history, prepared, inode, set())
    assert destination.read_bytes() == prepared
    publication.retain_temporary(temporary, history)
    next_bytes = b'{"new":"second prepared manifest"}\n'
    temporary.write_bytes(next_bytes)
    info = temporary.stat()
    publish(temporary, destination, history, next_bytes, (info.st_dev, info.st_ino), {digest(prepared)})
    assert destination.read_bytes() == next_bytes
    assert not temporary.exists()
    assert any(path.is_file() and path.read_bytes() == prepared for path in history.iterdir())


def test_foreign_manifest_arriving_at_actual_initial_link_is_preserved(tmp_path):
    temporary, destination, history, prepared, inode = prepare(tmp_path)
    foreign = b'{"owner":"authored concurrent destination"}\n'
    actual_link = publication.os.link
    crossed = []

    def arrive_then_link(source, target, *args, **kwargs):
        if source == temporary.name and target == destination.name and not crossed:
            destination.write_bytes(foreign)
            crossed.append(identity(destination))
        return actual_link(source, target, *args, **kwargs)

    with patch.object(publication.os, "link", arrive_then_link):
        with pytest.raises(publication.ManifestConflict):
            publish(temporary, destination, history, prepared, inode, set())
    assert crossed and identity(destination) == crossed[0]
    assert temporary.read_bytes() == prepared


@pytest.mark.parametrize("symlink", [False, True], ids=["regular", "symlink"])
def test_competing_destination_at_actual_exchange_is_restored_without_following(tmp_path, symlink):
    temporary, destination, history, prepared, inode = prepare(tmp_path)
    old = b'{"old":"acknowledged"}\n'
    destination.write_bytes(old)
    outside = tmp_path / "outside-preserved.json"
    outside.write_bytes(b"Authored outside bytes remain unchanged.\n")
    outside_before = identity(outside)
    actual_rename = publication._rename
    crossed = []

    def replace_then_exchange(directory, source, target, flags, **kwargs):
        if source == temporary.name and target == destination.name and flags == 2 and not crossed:
            staged = tmp_path / "incoming"
            if symlink:
                staged.symlink_to(outside)
            else:
                staged.write_bytes(b'{"owner":"authored competing destination"}\n')
            os.replace(staged, destination)
            crossed.append(identity(destination))
        return actual_rename(directory, source, target, flags, **kwargs)

    with patch.object(publication, "_rename", replace_then_exchange):
        with pytest.raises(publication.ManifestConflict):
            publish(temporary, destination, history, prepared, inode, {digest(old)})
    assert crossed and identity(destination) == crossed[0]
    assert destination.is_symlink() == symlink
    assert identity(outside) == outside_before
    assert any(path.is_file() and not path.is_symlink() and path.read_bytes() == prepared
               for path in history.iterdir())


def test_replaced_captured_temp_is_preserved_at_actual_history_move(tmp_path):
    temporary, destination, history, prepared, inode = prepare(tmp_path)
    old = b'{"old":"acknowledged"}\n'
    destination.write_bytes(old)
    actual_retain = publication._retain
    crossed = []

    def replace_then_retain(directory, name, history_fd, history_path):
        if name == temporary.name and not crossed:
            staged = tmp_path / "incoming-captured"
            staged.write_bytes(b'{"owner":"authored replacement of captured temporary"}\n')
            os.replace(staged, temporary)
            crossed.append(identity(temporary))
        return actual_retain(directory, name, history_fd, history_path)

    with patch.object(publication, "_retain", replace_then_retain):
        with pytest.raises(publication.ManifestConflict):
            publish(temporary, destination, history, prepared, inode, {digest(old)})
    assert crossed and identity(destination) == crossed[0]
    assert any(path.is_file() and path.read_bytes() == prepared for path in history.iterdir())


def test_rollback_exchange_preserves_a_newer_destination_in_history(tmp_path):
    temporary, destination, history, prepared, inode = prepare(tmp_path)
    first = b'{"owner":"first external manifest"}\n'
    destination.write_bytes(first)
    first_before = identity(destination)
    actual_rename = publication._rename
    crossed = []

    def replace_before_rollback(directory, source, target, flags, **kwargs):
        if target == destination.name and flags == 2 and kwargs.get("destination_directory") is not None and not crossed:
            staged = tmp_path / "incoming-during-rollback"
            staged.write_bytes(b'{"owner":"newer external manifest during rollback"}\n')
            os.replace(staged, destination)
            crossed.append(identity(destination))
        return actual_rename(directory, source, target, flags, **kwargs)

    with patch.object(publication, "_rename", replace_before_rollback):
        with pytest.raises(publication.ManifestConflict):
            publish(temporary, destination, history, prepared, inode, {digest(b"acknowledged older version")})
    assert crossed and identity(destination) == first_before
    assert any(path.is_file() and identity(path) == crossed[0] for path in history.iterdir())


def test_guarded_atomic_json_finally_preserves_replaced_prepared_alias(tmp_path):
    temporary, destination, history, _, _ = prepare(tmp_path)
    temporary.unlink()  # This test starts through the actual atomic_json writer.
    actual_publish = publication.publish_manifest
    crossed = []

    def publish_then_replace(path, target, *args, **kwargs):
        result = actual_publish(path, target, *args, **kwargs)
        staged = tmp_path / "incoming-before-finally"
        staged.write_bytes(b'{"owner":"external temporary replacement before finally"}\n')
        os.replace(staged, path)
        crossed.append(identity(path))
        return result

    with patch.object(publication, "publish_manifest", publish_then_replace):
        core.atomic_json(destination, {"new": "actual atomic writer"}, expected_hashes=set(),
                         history_directory=history)
    assert crossed
    assert destination.read_text().find("actual atomic writer") >= 0
    assert any(path.is_file() and identity(path) == crossed[0] for path in history.iterdir())
    assert not list(destination.parent.glob("manifest.json.tmp-*"))
