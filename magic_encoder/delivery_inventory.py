"""Bounded, read-only inventory of an actual delivery directory.

Copyright 2026 Magic Hour. SPDX-License-Identifier: GPL-3.0-or-later
"""
from __future__ import annotations

import os
from pathlib import Path
import stat

MAX_DELIVERY_ENTRIES = 100_000
MAX_DELIVERY_DEPTH = 32


def scan_delivery(root: Path, expected: dict[str, str], retained: set[str], *,
                  max_entries: int = MAX_DELIVERY_ENTRIES,
                  max_depth: int = MAX_DELIVERY_DEPTH) -> dict:
    """List expected and foreign entries without following directory links.

    `expected` contains relative POSIX paths and file/directory types. Retained
    prior output directories only affect the explanation, never readiness.
    An incomplete scan is a blocker. This function never opens foreign files.
    """
    entries, issues, seen = [], [], set()
    complete = True
    directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)

    def add(path, kind, classification, reason=None, *, blocking=True, info=None):
        entry = {"path": path, "type": kind, "classification": classification,
                 "blocking": blocking}
        if info is not None and classification in {"unlisted", "retained_prior_output", "symlink", "special"}:
            # Bind exclusions to their actual namespace entry without reading
            # any foreign payload. Expected manifests and directories change
            # during normal publication, so they deliberately omit this field.
            entry["stat_identity"] = {"dev": info.st_dev, "ino": info.st_ino,
                "type": stat.S_IFMT(info.st_mode), "size": info.st_size,
                "mtime_ns": info.st_mtime_ns, "ctime_ns": info.st_ctime_ns}
        if reason:
            entry["reason"] = reason
        entries.append(entry)
        if blocking:
            issues.append(entry)

    def prior(path):
        return any(path == prefix or path.startswith(prefix + "/") for prefix in retained)

    def same_object(left, right):
        return (left.st_dev, left.st_ino, stat.S_IFMT(left.st_mode), left.st_mtime_ns, left.st_ctime_ns) == (
            right.st_dev, right.st_ino, stat.S_IFMT(right.st_mode), right.st_mtime_ns, right.st_ctime_ns)

    def walk(fd, prefix, depth):
        nonlocal complete
        if depth > max_depth:
            complete = False
            add(prefix or ".", "directory", "scan_incomplete", "Delivery directory nesting exceeds the scan limit")
            return
        try:
            with os.scandir(fd) as listing:
                # Sorting is bounded too: never materialize an unbounded foreign
                # directory before enforcing the global entry budget.
                names = []
                for item in listing:
                    if len(entries) + len(names) >= max_entries:
                        complete = False
                        add(prefix or ".", "directory", "scan_incomplete", "Delivery folder exceeds the scan entry limit")
                        return
                    names.append(item.name)
        except OSError as exc:
            complete = False
            add(prefix or ".", "directory", "scan_incomplete", f"Cannot list delivery directory: {exc}")
            return
        for name in sorted(names):
            if len(entries) >= max_entries:
                complete = False
                add(prefix or ".", "directory", "scan_incomplete", "Delivery folder exceeds the scan entry limit")
                return
            relative = prefix + "/" + name if prefix else name
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError as exc:
                complete = False
                add(relative, "unknown", "scan_incomplete", f"Cannot inspect delivery entry: {exc}")
                continue
            seen.add(relative)
            kind = ("symlink" if stat.S_ISLNK(info.st_mode) else
                    "directory" if stat.S_ISDIR(info.st_mode) else
                    "file" if stat.S_ISREG(info.st_mode) else "special")
            if kind in ("symlink", "special"):
                add(relative, kind, kind, "Links and special entries cannot be included in a checked delivery folder", info=info)
            elif expected.get(relative) == kind:
                add(relative, kind, "expected", blocking=False)
            elif relative in expected:
                add(relative, kind, "wrong_type", f"Expected a {expected[relative]}")
            else:
                classification = "retained_prior_output" if prior(relative) else "unlisted"
                add(relative, kind, classification, "This path is outside the current verified output set", info=info)
            if kind == "directory":
                child_fd = None
                try:
                    child_fd = os.open(name, directory_flags, dir_fd=fd)
                    if not same_object(info, os.fstat(child_fd)):
                        raise OSError("Delivery directory changed during inspection")
                    walk(child_fd, relative, depth + 1)
                    if not same_object(info, os.stat(name, dir_fd=fd, follow_symlinks=False)):
                        raise OSError("Delivery directory changed during inspection")
                except OSError as exc:
                    complete = False
                    add(relative, "directory", "scan_incomplete", str(exc))
                finally:
                    if child_fd is not None:
                        os.close(child_fd)

    root_fd = None
    try:
        before = root.lstat()
        if not stat.S_ISDIR(before.st_mode):
            raise OSError("Delivery root is not a real directory")
        root_fd = os.open(root, directory_flags)
        if not same_object(before, os.fstat(root_fd)):
            raise OSError("Delivery root changed during inspection")
        walk(root_fd, "", 0)
        if not same_object(before, root.lstat()):
            raise OSError("Delivery root changed during inspection")
    except OSError as exc:
        complete = False
        add(".", "directory", "scan_incomplete", str(exc))
    finally:
        if root_fd is not None:
            os.close(root_fd)
    for relative, kind in sorted(expected.items()):
        if relative not in seen:
            classification = "receipt_missing" if Path(relative).name == "receipt.json" else "missing"
            add(relative, kind, classification, "Expected delivery member is missing")
    return {"complete": complete, "entry_limit": max_entries, "depth_limit": max_depth,
            "entries": entries, "issues": issues, "ready": complete and not issues}
