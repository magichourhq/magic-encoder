#!/usr/bin/env python3
"""Record phase2 interactions continuously on an owned native Xvfb display."""
from __future__ import annotations
import argparse
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def journey(args):
    sys.path.insert(0, str(ROOT))
    sources = {name:(ROOT/"magic_encoder"/name).read_bytes() for name in ("core.py","ui.py")}
    initial_hashes = {name:hashlib.sha256(data).hexdigest() for name,data in sources.items()}
    module_spec = importlib.util.spec_from_file_location("native_queue_journey", ROOT / "tests/test_native_queue_replanning.py")
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    args.workspace.mkdir(parents=True, exist_ok=False)
    evidence = args.output.parent / (args.output.stem + "-frames")
    snapshots = args.output.parent / (args.output.stem + "-tested-source")
    snapshots.mkdir(exist_ok=False)
    for name,data in sources.items():
        (snapshots/name).write_bytes(data)
    if args.cancel:
        receipt = module.run_cancel_journey(args.workspace, evidence, hold_ms=700, long_source=args.long_source)
    else:
        receipt = module.run_replanning_journey(args.workspace, evidence, hold_ms=900)
    final_hashes = {name:module.identity(ROOT/"magic_encoder"/name)["sha256"] for name in sources}
    receipt.update(recording=str(args.output), tested_core_sha256=initial_hashes["core.py"],
                   tested_ui_sha256=initial_hashes["ui.py"], final_source_hashes=final_hashes,
                   source_unchanged_during_capture=initial_hashes==final_hashes, screen=args.screen)
    args.output.with_suffix(".json").write_text(json.dumps(receipt, indent=2, default=str)+"\n")
    print(json.dumps({"outcome":receipt["outcome"], "elapsed_seconds":receipt["elapsed_seconds"], "recording":str(args.output)}))
    return 0 if initial_hashes==final_hashes else 75


def supervise(args):
    if args.output.exists() or args.workspace.exists():
        raise SystemExit("Use fresh recording and workspace paths; existing evidence is preserved")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    processes = []
    with args.output.with_suffix(".log").open("wb") as log:
        readfd, writefd = os.pipe()
        display_server = subprocess.Popen(["Xvfb", "-displayfd", str(writefd), "-screen", "0", args.screen+"x24", "-nolisten", "tcp"],
                                          pass_fds=(writefd,), stdout=log, stderr=log)
        processes.append(display_server)
        os.close(writefd)
        try:
            if not select.select([readfd], [], [], 5)[0]:
                raise RuntimeError("Private display did not start")
            with os.fdopen(readfd) as pipe:
                number = pipe.readline().strip()
            if not number.isdecimal() or display_server.poll() is not None:
                raise RuntimeError("Private display failed readiness")
            display = ":"+number
            env = dict(os.environ, DISPLAY=display, QT_QPA_PLATFORM="xcb", LD_LIBRARY_PATH=str(ROOT/"vendor/runtime-libs")+
                       (":"+os.environ["LD_LIBRARY_PATH"] if os.environ.get("LD_LIBRARY_PATH") else ""))
            wm = subprocess.Popen(["openbox"], env=env, stdout=log, stderr=log)
            processes.append(wm)
            recorder = subprocess.Popen(["/usr/bin/ffmpeg", "-nostdin", "-v", "error", "-f", "x11grab", "-framerate", "8", "-video_size", args.screen,
                                         "-i", display, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-threads", "1", "-pix_fmt", "yuv420p", str(args.output)],
                                        env=env, stdout=log, stderr=log)
            processes.append(recorder)
            child_args = [sys.executable, str(Path(__file__).resolve()), "--journey", "--workspace", str(args.workspace),
                          "--output", str(args.output), "--screen", args.screen]
            if args.cancel:
                child_args.append("--cancel")
            if args.long_source:
                child_args.extend(["--long-source", str(args.long_source)])
            child = subprocess.Popen(child_args, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=log)
            processes.append(child)
            stdout, _ = child.communicate(timeout=600)
            print(stdout.decode())
            recorder.send_signal(signal.SIGINT)
            recorder.wait(timeout=15)
            return child.returncode
        finally:
            for process in reversed(processes):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--screen", default="1366x768")
    parser.add_argument("--cancel", action="store_true", help="Record actual 600 second output checking cancellation and safe retry")
    parser.add_argument("--long-source", type=Path, help="Reuse an existing authored 600 second 64x64 source without changing it")
    parser.add_argument("--journey", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not re.fullmatch(r"[1-9][0-9]{2,3}x[1-9][0-9]{2,3}", args.screen):
        parser.error("Screen must be WIDTHxHEIGHT")
    width, height = map(int, args.screen.split("x"))
    if not (1060 <= width <= 3840 and 700 <= height <= 2160 and width % 2 == height % 2 == 0):
        parser.error("Use an even viewport between 1060x700 and 3840x2160")
    args.workspace = args.workspace.resolve()
    args.output = args.output.resolve()
    if args.long_source:
        args.long_source = args.long_source.resolve()
    return journey(args) if args.journey else supervise(args)

if __name__ == "__main__":
    raise SystemExit(main())
