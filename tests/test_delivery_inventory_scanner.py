"""Read-only scanner contracts, using real filesystem entries and races."""
import os
from pathlib import Path
import stat
import tempfile
from unittest.mock import patch

import magic_encoder.delivery_inventory as MODULE


def test_real_expected_unlisted_and_prior_entries_are_distinct():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "target/current").mkdir(parents=True)
        (root / "target/current/video.mp4").write_bytes(b"current")
        (root / "target/prior").mkdir()
        (root / "target/prior/video.mp4").write_bytes(b"prior preserved")
        (root / "empty-foreign").mkdir()
        expected = {"target": "directory", "target/current": "directory", "target/current/video.mp4": "file"}
        result = MODULE.scan_delivery(root, expected, {"target/prior"})
        assert result["complete"] and not result["ready"]
        assert {item["classification"] for item in result["issues"]} == {"retained_prior_output", "unlisted"}
        assert (root / "target/prior/video.mp4").read_bytes() == b"prior preserved"


def test_links_and_fifo_are_never_followed_or_opened():
    with tempfile.TemporaryDirectory() as temporary:
        base = Path(temporary)
        root = base / "delivery"; root.mkdir()
        outside = base / "outside"; outside.mkdir()
        (outside / "secret.mp4").write_bytes(b"outside stays outside")
        (root / "foreign-dir").symlink_to(outside, target_is_directory=True)
        (root / "foreign-file").symlink_to(outside / "secret.mp4")
        os.mkfifo(root / "pipe")
        result = MODULE.scan_delivery(root, {}, set())
        assert result["complete"] and not result["ready"]
        assert {item["path"] for item in result["entries"]} == {"foreign-dir", "foreign-file", "pipe"}
        assert sorted(item["classification"] for item in result["issues"]) == ["special", "symlink", "symlink"]
        assert (outside / "secret.mp4").read_bytes() == b"outside stays outside"


def test_directory_replaced_between_stat_and_open_does_not_traverse_target():
    with tempfile.TemporaryDirectory() as temporary:
        base = Path(temporary)
        root = base / "delivery"; root.mkdir()
        (root / "child").mkdir()
        outside = base / "outside"; outside.mkdir()
        (outside / "secret.mp4").write_bytes(b"do not traverse")
        original_open = os.open
        crossed = []

        def replace(name, flags, *args, **kwargs):
            if name == "child" and "dir_fd" in kwargs and not crossed:
                (root / "child").rename(base / "detached-child")
                (root / "child").symlink_to(outside, target_is_directory=True)
                crossed.append(True)
            return original_open(name, flags, *args, **kwargs)

        with patch.object(MODULE.os, "open", replace):
            result = MODULE.scan_delivery(root, {"child": "directory"}, set())
        assert crossed and not result["complete"] and not result["ready"]
        assert not any("secret.mp4" in item["path"] for item in result["entries"])
        assert (root / "child").is_symlink()
        assert (outside / "secret.mp4").read_bytes() == b"do not traverse"


def test_global_entry_and_depth_bounds_fail_explicitly_and_close_descriptors():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for i in range(9):
            (root / str(i)).touch()
        before = len(list(Path("/proc/self/fd").iterdir()))
        for _ in range(10):
            result = MODULE.scan_delivery(root, {}, set(), max_entries=3)
            assert not result["complete"] and not result["ready"]
            assert any(item["classification"] == "scan_incomplete" for item in result["issues"])
        (root / "deep/a/b/c").mkdir(parents=True)
        result = MODULE.scan_delivery(root, {}, set(), max_depth=1)
        assert not result["complete"] and not result["ready"]
        assert len(list(Path("/proc/self/fd").iterdir())) == before


def test_missing_receipt_and_non_file_replacement_are_explicit():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "video.mp4").mkdir()
        result = MODULE.scan_delivery(root, {"video.mp4": "file", "receipt.json": "file"}, set())
        assert not result["ready"]
        assert {item["classification"] for item in result["issues"]} == {"wrong_type", "receipt_missing"}


def test_foreign_stat_identity_changes_even_when_path_size_and_mtime_do_not():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        manifest = root / "manifest.json"
        manifest.write_bytes(b"acknowledged manifest")
        foreign = root / "excluded.txt"
        foreign.write_bytes(b"before")
        before_info = foreign.stat()
        expected = {"manifest.json": "file"}
        before = MODULE.scan_delivery(root, expected, set())
        foreign.write_bytes(b"after!")
        os.utime(foreign, ns=(before_info.st_atime_ns, before_info.st_mtime_ns))
        # The expected manifest can be regenerated without changing inventory.
        manifest.write_bytes(b"a different acknowledged manifest")
        after = MODULE.scan_delivery(root, expected, set())
        old = next(item for item in before["entries"] if item["path"] == foreign.name)
        new = next(item for item in after["entries"] if item["path"] == foreign.name)
        assert old["path"] == new["path"] and old["classification"] == new["classification"] == "unlisted"
        assert old["stat_identity"]["size"] == new["stat_identity"]["size"]
        assert old["stat_identity"]["mtime_ns"] == new["stat_identity"]["mtime_ns"]
        assert old["stat_identity"] != new["stat_identity"]
        assert old["stat_identity"]["ctime_ns"] != new["stat_identity"]["ctime_ns"]
        assert next(item for item in before["entries"] if item["path"] == manifest.name) == next(
            item for item in after["entries"] if item["path"] == manifest.name)


def test_retained_links_and_special_entries_record_lstat_identity_only():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "prior").mkdir()
        (root / "prior/output.mp4").write_bytes(b"preserved old output")
        (root / "link").symlink_to(root / "prior/output.mp4")
        os.mkfifo(root / "pipe")
        result = MODULE.scan_delivery(root, {}, {"prior"})
        assert result["complete"]
        for entry in result["entries"]:
            info = (root / entry["path"]).lstat()
            assert entry["stat_identity"] == {"dev": info.st_dev, "ino": info.st_ino,
                "type": stat.S_IFMT(info.st_mode), "size": info.st_size,
                "mtime_ns": info.st_mtime_ns, "ctime_ns": info.st_ctime_ns}
        assert next(item for item in result["entries"] if item["path"] == "link")["stat_identity"]["type"] == stat.S_IFLNK
        assert next(item for item in result["entries"] if item["path"] == "pipe")["stat_identity"]["type"] == stat.S_IFIFO
