"""Conditional local manifest publication without destroying a competing entry.

Copyright 2026 Magic Hour. SPDX-License-Identifier: GPL-3.0-or-later
"""
from __future__ import annotations

import ctypes
import errno
import hashlib
import os
from pathlib import Path
import stat
import sys
import uuid

MAX_MANIFEST_BYTES = 64 * 1024 * 1024


class ManifestConflict(RuntimeError):
    pass


def _identity(info):
    return info.st_dev, info.st_ino


def _entry(directory, name):
    """Read a bounded captured regular entry, never through a symbolic link."""
    info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_MANIFEST_BYTES:
        return info, None
    descriptor = os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=directory)
    try:
        before = os.fstat(descriptor)
        if _identity(info) != _identity(before) or not stat.S_ISREG(before.st_mode):
            return info, None
        value = hashlib.sha256()
        total = 0
        while True:
            block = os.read(descriptor, 1024 * 1024)
            if not block:
                break
            total += len(block)
            if total > MAX_MANIFEST_BYTES:
                return info, None
            value.update(block)
        after = os.fstat(descriptor)
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            return info, None
        return info, value.hexdigest()
    finally:
        os.close(descriptor)


def _rename(directory, source, destination, flags, *, destination_directory=None):
    if not sys.platform.startswith("linux"):
        raise ManifestConflict("This release requires Linux atomic manifest exchange; other platforms are unverified")
    library = ctypes.CDLL(None, use_errno=True)
    operation = getattr(library, "renameat2", None)
    if operation is None:
        raise ManifestConflict("The local runtime does not provide atomic manifest exchange")
    operation.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    operation.restype = ctypes.c_int
    destination_directory = directory if destination_directory is None else destination_directory
    if operation(directory, os.fsencode(source), destination_directory, os.fsencode(destination), flags) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def _retain(directory, name, history, history_path):
    """Capture the actual namespace entry without deleting or replacing one."""
    for _ in range(100):
        saved_name = uuid.uuid4().hex + ".entry"
        try:
            _rename(directory, name, saved_name, 1, destination_directory=history)
        except FileExistsError:
            continue
        except FileNotFoundError:
            return None
        os.fsync(history)
        os.fsync(directory)
        return history_path / saved_name
    raise ManifestConflict("No unused publication history filename was available; the temporary entry was preserved")


def retain_temporary(path: Path, history_directory: Path):
    """Atomically retain a leftover entry, including a concurrent replacement.

    Checking a shared filename and then unlinking it cannot preserve a writer
    that replaces the entry between those operations. History is append-only;
    the actual entry is moved create-only, with no check-then-delete step.
    """
    directory = history = None
    try:
        directory = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))
        history = os.open(history_directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))
        return _retain(directory, path.name, history, history_directory)
    finally:
        if history is not None:
            os.close(history)
        if directory is not None:
            os.close(directory)


def publish_manifest(temporary: Path, destination: Path, expected_hashes: set[str],
                     prepared_identity, prepared_hash, *, history_directory: Path):
    """Capture the actual old namespace entry atomically, then validate it.

    Every displaced version is retained outside the delivery folder. Failed
    exchanges restore the captured old entry when possible and retain any
    entry displaced by that restoration too. No public entry is unlinked.
    """
    directory = os.open(destination.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))
    history = None
    try:
        history = os.open(history_directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))
        # Initial publication is create-only, even if a foreign entry arrives
        # between the caller's ownership check and this operation.
        try:
            os.link(temporary.name, destination.name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        except FileExistsError:
            if not expected_hashes:
                raise ManifestConflict("A delivery manifest appeared during creation; the existing entry was preserved") from None
            try:
                _rename(directory, temporary.name, destination.name, 2)  # RENAME_EXCHANGE
            except OSError as error:
                raise ManifestConflict(f"Atomic manifest exchange was unavailable; existing entries were preserved: {error}") from error
            saved = _retain(directory, temporary.name, history, history_directory)
            try:
                if saved is None:
                    raise FileNotFoundError("The displaced manifest disappeared before capture")
                _, actual = _entry(history, saved.name)
                valid_previous = actual in expected_hashes
            except OSError:
                valid_previous = False
            if not valid_previous:
                if saved is not None:
                    try:
                        _rename(history, saved.name, destination.name, 2, destination_directory=directory)
                    except (OSError, ManifestConflict):
                        try:
                            _rename(history, saved.name, destination.name, 1, destination_directory=directory)
                        except (OSError, ManifestConflict):
                            pass
                os.fsync(history)
                os.fsync(directory)
                raise ManifestConflict(f"Delivery manifest changed during publication. Captured versions were preserved at {destination} and {history_directory}")
            current, actual_new = _entry(directory, destination.name)
            if _identity(current) != prepared_identity or actual_new != prepared_hash:
                raise ManifestConflict(f"Delivery manifest changed after exchange; the captured prior manifest was preserved at {saved}")
        else:
            current, actual_new = _entry(directory, destination.name)
            if _identity(current) != prepared_identity or actual_new != prepared_hash:
                raise ManifestConflict("The newly created delivery manifest changed during publication")
        os.fsync(directory)
    finally:
        if history is not None:
            os.close(history)
        os.close(directory)
