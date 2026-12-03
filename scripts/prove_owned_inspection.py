#!/usr/bin/env python3
"""Actual isolated inspection owner-only death barriers. GPL-3.0-or-later.

Copyright 2026 Magic Hour. This harness is never imported by the application.
"""
from __future__ import annotations
import argparse
import array
import ctypes
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import termios
import time
import traceback
import uuid

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "pyproject.toml").is_file())
KINDS = ("video-frames", "audio-timeline", "pcm")


def utc():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def identity(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return {"pid": pid, "state": fields[0], "parent_pid": int(fields[1]), "start_ticks": fields[19],
            "exe": os.readlink(f"/proc/{pid}/exe") if fields[0] not in {"Z", "X"} else None}


def write_json(path, data):
    temporary = path.with_name(path.name + ".new-" + uuid.uuid4().hex)
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def worker(args):
    sys.path.insert(0, str(args.snapshot))
    from magic_encoder import core
    real_popen = core.subprocess.Popen

    def observed(command, *positional, **keywords):
        name = Path(command[0]).name
        match = ((args.kind == "pcm" and name == "ffmpeg" and "pcm_f32le" in command)
                 or (args.kind == "video-frames" and name == "ffprobe" and "-show_frames" in command
                     and any("frame=" in str(value) and "width" in str(value) for value in command))
                 or (args.kind == "audio-timeline" and name == "ffprobe" and "-show_frames" in command
                     and any("frame=" in str(value) and "nb_samples" in str(value) for value in command)))
        if match:
            keywords = {**keywords, "pipesize": 4096}
        process = real_popen(command, *positional, **keywords)
        try:
            observed_identity = identity(process.pid)
        except (FileNotFoundError, ProcessLookupError):
            observed_identity = {"pid": process.pid, "exited_before_identity_read": True}
        with (args.case / "children.ndjson").open("a", encoding="utf-8") as ledger:
            ledger.write(json.dumps(observed_identity) + "\n")
            ledger.flush()
            os.fsync(ledger.fileno())
        if not match:
            return process
        descriptor = os.pidfd_open(process.pid)
        try:
            limit = time.monotonic() + 30
            available = array.array("i", [0])
            while time.monotonic() < limit:
                fcntl.ioctl(process.stdout.fileno(), termios.FIONREAD, available, True)
                if available[0] > 0:
                    signal.pidfd_send_signal(descriptor, signal.SIGSTOP)
                    child = identity(process.pid)
                    deadline = time.monotonic() + 2
                    while child["state"] not in {"T", "t"} and time.monotonic() < deadline:
                        time.sleep(.001)
                        child = identity(process.pid)
                    assert child["state"] in {"T", "t"}, child
                    write_json(args.case / "barrier.json", {"at": utc(), "kind": args.kind,
                        "owner": identity(os.getpid()), "child": child, "command": command,
                        "actual_stdout_bytes_available": available[0], "core_sha256": digest(core.__file__),
                        "spawn_executable": str(keywords.get("executable"))})
                    time.sleep(300)
                    raise AssertionError("Outer observer did not terminate the actual owner")
                if process.poll() is not None:
                    raise AssertionError("Decoder exited before the actual decoded-output barrier")
                time.sleep(.002)
            raise AssertionError("Decoder did not produce actual inspection bytes")
        finally:
            if process.poll() is None:
                signal.pidfd_send_signal(descriptor, signal.SIGKILL)
            process.wait(timeout=5)
            os.close(descriptor)

    core.subprocess.Popen = observed
    tools = core.LocalTools(ffmpeg=str(args.ffmpeg), ffprobe=str(args.ffprobe))
    core.inspect_media(args.media, tools)
    raise AssertionError("Inspection completed without reaching the requested real barrier")


def wait_child(pid, timeout=5):
    limit = time.monotonic() + timeout
    while time.monotonic() < limit:
        try:
            waited, status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            return None
        if waited:
            return os.waitstatus_to_exitcode(status)
        time.sleep(.01)
    raise AssertionError(f"Recorded child {pid} was not reaped")


def run_case(args, run, kind, snapshot, media):
    case = run / kind
    case.mkdir()
    owner = child = owner_fd = child_fd = None
    result = {"kind": kind, "started_at": utc()}
    try:
        with (case / "stdout.log").open("xb") as stdout, (case / "stderr.log").open("xb") as stderr:
            owner = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--worker", "--kind", kind,
                "--snapshot", str(snapshot), "--media", str(media), "--case", str(case),
                "--ffmpeg", str(args.ffmpeg), "--ffprobe", str(args.ffprobe)],
                stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr)
        owner_fd = os.pidfd_open(owner.pid)
        limit = time.monotonic() + 60
        barrier_path = case / "barrier.json"
        while not barrier_path.is_file() and time.monotonic() < limit:
            if owner.poll() is not None:
                raise AssertionError(f"Actual inspection owner exited {owner.returncode}; inspect {case}")
            time.sleep(.01)
        barrier = json.loads(barrier_path.read_text())
        assert identity(owner.pid)["start_ticks"] == barrier["owner"]["start_ticks"]
        child = barrier["child"]["pid"]
        child_fd = os.pidfd_open(child)
        assert identity(child)["start_ticks"] == barrier["child"]["start_ticks"]
        assert barrier["actual_stdout_bytes_available"] > 0
        signal.pidfd_send_signal(owner_fd, signal.SIGKILL)
        assert owner.wait(timeout=5) == -signal.SIGKILL
        died = bool(select.select([child_fd], [], [], 1.0)[0])
        result.update(barrier=barrier, owner_exit=owner.returncode,
                      child_died_without_cleanup_signal=died, cleanup_signal_required=not died)
        if not died:
            signal.pidfd_send_signal(child_fd, signal.SIGKILL)
        result["adopted_child_exit"] = wait_child(child)
        assert result["adopted_child_exit"] == -signal.SIGKILL
        if args.expect_fixed:
            assert died, f"{kind} child survived parent-only SIGKILL"
        result.update(status="passed", finished_at=utc())
        write_json(case / "receipt.json", result)
        return result
    except BaseException as exc:
        result.update(status="failed", error=str(exc), traceback=traceback.format_exc(), finished_at=utc())
        write_json(case / "receipt.json", result)
        raise
    finally:
        if owner is not None and owner.poll() is None:
            signal.pidfd_send_signal(owner_fd, signal.SIGKILL)
            owner.wait(timeout=5)
        if child_fd is not None:
            if not select.select([child_fd], [], [], 0)[0]:
                signal.pidfd_send_signal(child_fd, signal.SIGKILL)
            wait_child(child)
            os.close(child_fd)
        if owner_fd is not None:
            os.close(owner_fd)
        ledger = case / "children.ndjson"
        if ledger.is_file():
            for line in ledger.read_text().splitlines():
                recorded = json.loads(line)
                try:
                    current = identity(recorded["pid"])
                except (FileNotFoundError, ProcessLookupError):
                    continue
                if recorded.get("start_ticks") != current["start_ticks"]:
                    continue
                descriptor = os.pidfd_open(recorded["pid"])
                try:
                    if not select.select([descriptor], [], [], 0)[0]:
                        signal.pidfd_send_signal(descriptor, signal.SIGKILL)
                    wait_child(recorded["pid"])
                finally:
                    os.close(descriptor)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for tool in ("ffmpeg", "ffprobe"):
        default = ROOT / "vendor/bin" / tool
        parser.add_argument("--" + tool, type=Path, default=default if default.is_file() else Path(shutil.which(tool) or tool))
    parser.add_argument("--expect-fixed", action="store_true")
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--kind", choices=KINDS)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--media", type=Path)
    parser.add_argument("--case", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "evidence/owned-inspection-death")
    args = parser.parse_args()
    if args.worker:
        return worker(args)
    if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "Cannot establish isolated harness subreaper")
    run = args.output / ("run-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8])
    run.mkdir(parents=True, exist_ok=False)
    receipt = {"started_at": utc(), "expect_fixed": args.expect_fixed, "driver_sha256": digest(__file__),
               "tools": {name: {"path": str(getattr(args, name).resolve()), "sha256": digest(getattr(args, name))}
                         for name in ("ffmpeg", "ffprobe")}}
    try:
        snapshot = run / "snapshot"
        shutil.copytree(ROOT / "magic_encoder", snapshot / "magic_encoder", ignore=shutil.ignore_patterns("__pycache__"))
        helper = ROOT / "vendor/bin/magic-encoder-owned-tool"
        if args.expect_fixed:
            assert helper.is_file() and os.access(helper, os.X_OK), "Build the actual shipping media helper first"
        if helper.is_file():
            (snapshot / "vendor/bin").mkdir(parents=True)
            shutil.copy2(helper, snapshot / "vendor/bin" / helper.name)
            receipt["helper_sha256"] = digest(helper)
        media = ROOT / "fixtures/campaign/06_unchanged.mp4"
        before = {"sha256": digest(media), "mtime_ns": media.stat().st_mtime_ns}
        receipt["source_before"] = before
        receipt["cases"] = [run_case(args, run, kind, snapshot, media) for kind in KINDS]
        receipt["source_after"] = {"sha256": digest(media), "mtime_ns": media.stat().st_mtime_ns}
        assert receipt["source_after"] == before
        receipt.update(status="passed", finished_at=utc())
        write_json(run / "receipt.json", receipt)
        print(json.dumps({"status": "passed", "receipt": str(run / "receipt.json")}))
        return 0
    except BaseException as exc:
        receipt.update(status="failed", error=str(exc), traceback=traceback.format_exc(), finished_at=utc())
        write_json(run / "receipt.json", receipt)
        print(json.dumps({"status": "failed", "receipt": str(run / "receipt.json"), "error": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
