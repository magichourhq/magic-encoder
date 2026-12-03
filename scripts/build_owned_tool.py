#!/usr/bin/env python3
"""Compile the original GPL Linux launcher locally, without downloads.

Copyright 2026 Magic Hour. SPDX-License-Identifier: GPL-3.0-or-later
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save_json(path, data):
    temporary = path.with_name(path.name + ".new-" + uuid.uuid4().hex)
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default=os.environ.get("CC", "cc"))
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("The protected media launcher currently requires Linux")
    compiler = shutil.which(args.compiler)
    if not compiler:
        parser.error("A local C compiler is required. Install the system build tools, then rerun this command.")
    source = ROOT / "scripts/owned_tool_launcher.c"
    target = ROOT / "vendor/bin/magic-encoder-owned-tool"
    target.parent.mkdir(parents=True, exist_ok=True)
    for part in [target.parent, *target.parent.parents]:
        if part.is_symlink():
            parser.error(f"Build destination contains a symbolic link: {part}")
    if target.is_symlink() or (target.exists() and not stat.S_ISREG(target.stat().st_mode)):
        parser.error("Refusing to replace a nonregular media launcher")
    import fcntl
    lock = (target.parent / ".owned-tool-build.lock").open("a+b")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        parser.error("Another local launcher build is running")
    started = datetime.now(timezone.utc)
    run = ROOT / "evidence/owned-tool-build" / (started.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8])
    run.mkdir(parents=True, exist_ok=False)
    temporary = target.with_name(target.name + ".new-" + uuid.uuid4().hex)
    command = [compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-fPIE", "-pie",
               "-D_FORTIFY_SOURCE=2", "-fstack-protector-strong", "-Wl,-z,relro,-z,now",
               "-o", str(temporary), str(source)]
    receipt = {"started_at": started.isoformat(), "platform": platform.platform(),
               "machine": platform.machine(), "command": command, "compiler": str(Path(compiler).resolve()),
               "compiler_sha256": digest(Path(compiler).resolve()), "source": str(source),
               "source_sha256": digest(source), "build_recipe_sha256": digest(__file__)}
    try:
        version = subprocess.run([compiler, "--version"], capture_output=True, check=True, timeout=15)
        receipt["compiler_version"] = version.stdout.decode("utf-8", "replace")
        result = subprocess.run(command, capture_output=True, timeout=60)
        (run / "compiler.stdout.log").write_bytes(result.stdout)
        (run / "compiler.stderr.log").write_bytes(result.stderr)
        receipt["compiler_exit_code"] = result.returncode
        if result.returncode:
            raise RuntimeError("C compilation failed; inspect the retained compiler logs")
        if digest(source) != receipt["source_sha256"] or digest(__file__) != receipt["build_recipe_sha256"]:
            raise RuntimeError("Launcher source or build recipe changed while compiling")
        if temporary.read_bytes()[:4] != b"\x7fELF":
            raise RuntimeError("Compiler did not produce an ELF executable")
        temporary.chmod(0o755)
        with temporary.open("rb") as stream:
            os.fsync(stream.fileno())
        for name, probe in (("readelf", ["readelf", "-d", str(temporary)]), ("ldd", ["ldd", str(temporary)])):
            result = subprocess.run(probe, capture_output=True, check=True, timeout=15)
            (run / (name + ".txt")).write_bytes(result.stdout + result.stderr)
            receipt[name] = result.stdout.decode("utf-8", "replace")
        receipt.update(output=str(target), output_sha256=digest(temporary), output_size_bytes=temporary.stat().st_size,
                       output_mode=oct(stat.S_IMODE(temporary.stat().st_mode)), status="passed")
        os.replace(temporary, target)
        descriptor = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        receipt["finished_at"] = datetime.now(timezone.utc).isoformat()
        save_json(run / "receipt.json", receipt)
        save_json(target.with_name(target.name + ".build.json"), {**receipt, "receipt": str(run / "receipt.json")})
        print(json.dumps({"status": "passed", "output": str(target), "sha256": receipt["output_sha256"], "receipt": str(run / "receipt.json")}))
        return 0
    except BaseException as exc:
        receipt.update(status="failed", error=str(exc), finished_at=datetime.now(timezone.utc).isoformat())
        save_json(run / "receipt.json", receipt)
        raise
    finally:
        temporary.unlink(missing_ok=True)
        lock.close()


if __name__ == "__main__":
    raise SystemExit(main())
