"""Bounded local artifact identities for packaging and offline checks.

SPDX-License-Identifier: GPL-3.0-or-later
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import tarfile


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def path_identity(path: Path, *, relative_to: Path | None = None, mtime=True) -> dict:
    path = Path(path)
    info = path.lstat()
    record = {"path": str(path.relative_to(relative_to)) if relative_to is not None else str(path),
              "mode": stat.S_IMODE(info.st_mode)}
    if mtime:
        record["mtime_ns"] = info.st_mtime_ns
    if stat.S_ISREG(info.st_mode):
        record.update(type="file", bytes=info.st_size, sha256=digest(path))
    elif stat.S_ISDIR(info.st_mode):
        record["type"] = "directory"
    elif stat.S_ISLNK(info.st_mode):
        record.update(type="symlink", target=os.readlink(path))
    else:
        raise RuntimeError(f"Unexpected special file in an artifact: {path}")
    return record


def tree_identity(root: Path, *, mtime=True, limit=20000) -> list[dict]:
    """List all entries without following directory links."""
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise RuntimeError(f"Expected a real artifact folder: {root}")
    result = [path_identity(root, relative_to=root, mtime=mtime)]
    pending = [root]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as iterator:
            paths = sorted((Path(entry.path) for entry in iterator), key=lambda path: path.name)
        for path in paths:
            record = path_identity(path, relative_to=root, mtime=mtime)
            result.append(record)
            if len(result) > limit:
                raise RuntimeError(f"Artifact inventory exceeds {limit} entries: {root}")
            if record["type"] == "directory":
                pending.append(path)
    return sorted(result, key=lambda record: record["path"])


def identity_digest(records) -> str:
    return hashlib.sha256(json.dumps(records, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def real_path(path: Path) -> Path:
    path = Path(os.path.abspath(path))
    for part in (path, *path.parents):
        if part.is_symlink():
            raise RuntimeError(f"Choose a real local path, not a symbolic link: {part}")
    return path


def reserve_roots(paths: list[Path]) -> list[Path]:
    paths = [real_path(path) for path in paths]
    for index, path in enumerate(paths):
        if path.exists():
            raise RuntimeError(f"Use a fresh artifact directory; this path already exists: {path}")
        for other in paths[index + 1:]:
            if path == other or path in other.parents or other in path.parents:
                raise RuntimeError("Build, output and evidence directories must not overlap")
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.mkdir()
    return paths


def validate_archive(path: Path, *, expected_root: str | None = None, limit=20000) -> list[dict]:
    """Reject unsafe or duplicate tar members before extracting a local package."""
    result, names, roots, links = [], set(), set(), set()
    with tarfile.open(path) as archive:
        for member in archive:
            if len(result)>=limit:
                raise RuntimeError(f'Archive inventory exceeds {limit} members')
            name = Path(member.name)
            if name.is_absolute() or ".." in name.parts or not name.parts:
                raise RuntimeError(f"Unsafe archive member: {member.name}")
            normalized = name.as_posix().rstrip("/")
            if normalized in names:
                raise RuntimeError(f"Duplicate archive member: {member.name}")
            names.add(normalized)
            roots.add(name.parts[0])
            if any(parent.as_posix() in links for parent in name.parents):
                raise RuntimeError(f'Archive member traverses a symlink: {member.name}')
            if not (member.isfile() or member.isdir() or member.issym()):
                raise RuntimeError(f"Unsupported archive member type: {member.name}")
            if member.issym():
                if any(previous.startswith(normalized + '/') for previous in names if previous != normalized):
                    raise RuntimeError(f'Archive symlink replaces an earlier parent: {member.name}')
                links.add(normalized)
                target = Path(member.linkname)
                if target.is_absolute():
                    raise RuntimeError(f"Absolute archive symlink: {member.name}")
                # Lexical normalization must stay inside the one package root.
                combined = Path(os.path.normpath(str(name.parent / target)))
                if not combined.parts or combined.parts[0] != name.parts[0] or ".." in combined.parts:
                    raise RuntimeError(f"Archive symlink leaves the package: {member.name}")
            result.append({"path": normalized, "type": "symlink" if member.issym() else "directory" if member.isdir() else "file",
                           "bytes": member.size, "mode": member.mode,
                           **({"target": member.linkname} if member.issym() else {})})
    if len(roots) != 1 or (expected_root is not None and roots != {expected_root}):
        raise RuntimeError("Expected exactly the recorded package root in the archive")
    return result
