"""Named local delivery contracts. SPDX-License-Identifier: GPL-3.0-or-later.
"""
from __future__ import annotations

from contextlib import contextmanager
import dataclasses
import json
import os
from pathlib import Path
import stat
import sys
import unicodedata
import uuid

from .core import EncoderError, Preset, fsync_dir, safe_directory
from .atomic_manifest import ManifestConflict, retain_temporary

FORMAT = "magic-encoder-preset"
SCHEMA_VERSION = 1
MAX_BYTES = 64 * 1024
SUFFIX = ".magic-preset.json"
LOCK_CONTENT = b"Magic Encoder preset library lock version 1\n"
PRESET_FIELDS = {field.name for field in dataclasses.fields(Preset)}


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise EncoderError(f"Preset file repeats a JSON field: {key}")
        result[key] = value
    return result


def _constant(value):
    raise EncoderError(f"Preset file has a non-finite number: {value}")


def _name_key(name: str) -> str:
    if (not isinstance(name, str) or not name or name != name.strip()
            or len(name) > 120 or not name.isprintable()):
        raise EncoderError("Give the preset a name of 1 to 120 printable characters without surrounding spaces")
    return unicodedata.normalize("NFC", name).casefold()


def _preset(values: dict, *, complete: bool) -> Preset:
    if not isinstance(values, dict) or (complete and set(values) != PRESET_FIELDS):
        raise EncoderError("Preset requirements have missing or unrecognized fields")
    try:
        preset = Preset.from_dict(values)
    except (TypeError, ValueError, OverflowError) as exc:
        raise EncoderError(f"Invalid preset requirements: {exc}") from None
    _name_key(preset.name)
    return preset


def decode_json(raw: bytes):
    """The shared bounded reader also supports the legacy raw preset syntax."""
    if len(raw) > MAX_BYTES:
        raise EncoderError("Preset file is larger than 64 KiB")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_constant=_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise EncoderError(f"Cannot read this UTF-8 preset file: {exc}") from None


def _decode_document(data) -> Preset:
    if not isinstance(data, dict) or set(data) != {"format", "schema_version", "preset"}:
        raise EncoderError("Preset file has missing or unrecognized fields")
    if (data["format"] != FORMAT or type(data["schema_version"]) is not int
            or data["schema_version"] != SCHEMA_VERSION):
        raise EncoderError("This preset file format or version is unsupported")
    return _preset(data["preset"], complete=True)


def decode_preset_document(raw: bytes) -> Preset:
    return _decode_document(decode_json(raw))


def encode_preset_document(preset: Preset) -> bytes:
    preset = _preset(preset.to_dict(), complete=True)
    data = {"format": FORMAT, "schema_version": SCHEMA_VERSION, "preset": preset.to_dict()}
    raw = (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True,
                      allow_nan=False) + "\n").encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise EncoderError("Preset file is larger than 64 KiB")
    return raw


def _read_bytes(path: Path) -> bytes:
    path = Path(path)
    safe_directory(path.parent)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                raise EncoderError("Choose a regular preset file no larger than 64 KiB")
            raw = stream.read(MAX_BYTES + 1)
    except OSError as exc:
        raise EncoderError(f"Cannot open local preset file: {exc}") from None
    if len(raw) > MAX_BYTES:
        raise EncoderError("Preset file is larger than 64 KiB")
    return raw


def load_preset_file(path: Path) -> Preset:
    return decode_preset_document(_read_bytes(path))


def load_preset_batch(path: Path) -> list[Preset]:
    """Read a portable document, or the existing raw object/list CLI syntax."""
    data = decode_json(_read_bytes(path))
    if isinstance(data, dict) and any(key in data for key in ("format", "schema_version", "preset")):
        return [_decode_document(data)]
    values = data if isinstance(data, list) else [data]
    if not values or len(values) > 16:
        raise EncoderError("Select between one and 16 delivery presets")
    presets = [_preset(value, complete=False) for value in values]
    if len({preset.id for preset in presets}) != len(presets):
        raise EncoderError("Use a distinct preset ID for each destination")
    return presets


def _write_bytes_new(path: Path, payload: bytes) -> Path:
    """Create only: the committed path is never replaced, including symlinks."""
    path = Path(path)
    parent = safe_directory(path.parent)
    path = parent / path.name
    history = parent / ".magic-encoder-preset-history"
    try:
        history.mkdir(mode=0o700, exist_ok=True)
    except OSError as exc:
        raise EncoderError(f"Cannot retain preset publication history: {exc}") from None
    history = safe_directory(history)
    temporary = parent / (".magic-preset-stage-" + uuid.uuid4().hex)
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path, follow_symlinks=False)
        fsync_dir(parent)
    except FileExistsError:
        raise
    except OSError as exc:
        raise EncoderError(f"This folder cannot save a preset atomically: {exc}") from None
    finally:
        try:
            retain_temporary(temporary, history)
        except (OSError, ManifestConflict) as exc:
            raise EncoderError(f"Preset publication history could not be retained. The temporary entry was preserved at {temporary}: {exc}") from None
    return path


def export_preset_file(path: Path, preset: Preset) -> Path:
    try:
        return _write_bytes_new(path, encode_preset_document(preset))
    except FileExistsError:
        raise EncoderError("A file already exists there. Choose another file name.") from None


def default_preset_directory() -> Path:
    explicit = os.environ.get("MAGIC_ENCODER_PRESET_DIR")
    if explicit is not None:
        path = Path(explicit).expanduser()
        if not explicit or not path.is_absolute():
            raise EncoderError("MAGIC_ENCODER_PRESET_DIR must name an absolute local folder")
        return path
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        if not local or not Path(local).is_absolute():
            raise EncoderError("Choose an absolute MAGIC_ENCODER_PRESET_DIR for local presets")
        return Path(local) / "Magic Encoder" / "presets"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Magic Encoder" / "presets"
    base = os.environ.get("XDG_DATA_HOME", "")
    root = Path(base) if base and Path(base).is_absolute() else Path.home() / ".local" / "share"
    return root / "magic-encoder" / "presets"


class PresetLibrary:
    def __init__(self, directory: Path | None = None):
        self.directory = Path(directory) if directory is not None else default_preset_directory()
        if not self.directory.is_absolute():
            raise EncoderError("Choose an absolute local folder for the preset library")

    def _directory(self, *, create=False) -> Path | None:
        for part in (self.directory, *self.directory.parents):
            if part.is_symlink():
                raise EncoderError(f"Choose a real preset folder, not a symbolic link: {part}")
        if create:
            self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            self.directory.lstat()
        except FileNotFoundError:
            return None
        return safe_directory(self.directory)

    def list(self) -> list[Preset]:
        directory = self._directory()
        if directory is None:
            return []
        entries = []
        ids, names = set(), set()
        # scandir reports permission failures instead of silently returning an
        # empty library. Every recognized entry must be valid before selection.
        with os.scandir(directory) as iterator:
            paths = [Path(item.path) for item in iterator if item.name.endswith(SUFFIX)]
        for path in sorted(paths):
            preset = load_preset_file(path)
            key = _name_key(preset.name)
            if preset.id in ids or key in names:
                raise EncoderError("Preset library repeats a preset name or ID")
            if path.name != preset.id + SUFFIX:
                raise EncoderError("Preset file name does not match its destination ID")
            ids.add(preset.id)
            names.add(key)
            entries.append(preset)
        return sorted(entries, key=lambda preset: (_name_key(preset.name), preset.id))

    def get(self, preset_id: str) -> Preset:
        for preset in self.list():
            if preset.id == preset_id:
                return preset
        raise EncoderError(f"No saved preset has this ID: {preset_id}")

    @contextmanager
    def _locked(self):
        if os.name != "posix":
            raise EncoderError("Atomic preset-library writes currently require a POSIX local filesystem. Use an explicit preset file here.")
        import fcntl
        directory = self._directory(create=True)
        lock = directory / ".magic-encoder-preset-lock"
        try:
            _write_bytes_new(lock, LOCK_CONTENT)
        except FileExistsError:
            pass
        flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        descriptor = os.open(lock, flags)
        with os.fdopen(descriptor, "r+b") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_size != len(LOCK_CONTENT)
                    or stream.read(len(LOCK_CONTENT) + 1) != LOCK_CONTENT):
                raise EncoderError("An unrelated file occupies the preset library lock path")
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise EncoderError("The preset library is busy. Try again.") from None
            current = lock.lstat()
            if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
                raise EncoderError("The preset library lock changed. Try again.")
            yield directory

    def _save(self, preset: Preset) -> Preset:
        _preset(preset.to_dict(), complete=True)
        with self._locked() as directory:
            for current in self.list():
                if current.id == preset.id:
                    raise EncoderError("That preset ID is already saved. Save a named copy.")
                if _name_key(current.name) == _name_key(preset.name):
                    raise EncoderError("That preset name is already saved. Choose a different name.")
            export_preset_file(directory / (preset.id + SUFFIX), preset)
        return preset

    def save_copy(self, preset: Preset, name: str) -> Preset:
        _name_key(name)
        return self._save(dataclasses.replace(preset, id="preset-" + uuid.uuid4().hex, name=name))

    def import_file(self, path: Path) -> Preset:
        return self._save(load_preset_file(path))
