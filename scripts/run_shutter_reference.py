#!/usr/bin/env python3
"""Run an isolated, recorded native Shutter reference session.

Requires the separately prepared official jar and extracted ARM64 Java runtime.
It does not distribute, download or modify Shutter Encoder or system packages.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=ROOT / "evidence" / "baseline-runtime")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=1200)
    parser.add_argument("--java", type=Path, help="Exact isolated Java executable; defaults to prepared Java21")
    parser.add_argument("--reference-label", default="Official Shutter Encoder20.5 jar on ARM64 Java21; external system FFmpeg6.1.1")
    args = parser.parse_args()
    runtime, output = args.runtime.resolve(), args.output.resolve()
    if output.exists():
        raise SystemExit("Choose a fresh evidence folder. Existing evidence is preserved.")
    java = args.java.resolve() if args.java else runtime / "root/usr/lib/jvm/java-21-openjdk-arm64/bin/java"
    jar = runtime / "shutter/Shutter Encoder.jar"
    if not java.is_file() or not jar.is_file():
        raise SystemExit("Prepare the isolated runtime described in docs/reference-protocol.md first.")
    output.mkdir(parents=True)
    home = runtime / "home"
    stop_file = output / "STOP"
    processes = []
    receipt = {"started_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(), "status": "starting", "reference": args.reference_label, "runtime": str(runtime), "java": str(java), "output": str(output), "max_heap_mb": 512, "stop_file": str(stop_file)}
    with (output / "native.log").open("wb") as log:
        readfd, writefd = os.pipe()
        xvfb = subprocess.Popen(["Xvfb", "-displayfd", str(writefd), "-screen", "0", "1440x1000x24", "-nolisten", "tcp"], pass_fds=(writefd,), stdout=log, stderr=log)
        processes.append(xvfb)
        os.close(writefd)
        try:
            if not select.select([readfd], [], [], 5)[0]:
                raise RuntimeError("Private native display failed to start")
            with os.fdopen(readfd) as display_pipe:
                number = display_pipe.readline().strip()
            if not number.isdecimal() or xvfb.poll() is not None:
                raise RuntimeError("Private native display did not report a ready display number")
            display = ":" + number
            env = dict(os.environ, DISPLAY=display, HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"))
            wm = subprocess.Popen(["openbox"], env=env, stdout=log, stderr=log)
            processes.append(wm)
            recorder = subprocess.Popen(["/usr/bin/ffmpeg", "-nostdin", "-v", "error", "-f", "x11grab", "-framerate", "6", "-video_size", "1440x1000", "-i", display, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-threads", "1", "-pix_fmt", "yuv420p", str(output / "native-recording.mp4")], env=env, stdout=log, stderr=log)
            processes.append(recorder)
            cpus = sorted(os.sched_getaffinity(0))[:2]
            shutter = subprocess.Popen([str(java), "-Xms64m", "-Xmx512m", "-Duser.home=" + str(home), "-Dhttp.proxyHost=127.0.0.1", "-Dhttp.proxyPort=9", "-Dhttps.proxyHost=127.0.0.1", "-Dhttps.proxyPort=9", "-jar", str(jar)], cwd=jar.parent, env=env, stdout=log, stderr=log, preexec_fn=lambda: os.sched_setaffinity(0, cpus))
            processes.append(shutter)
            receipt.update(status="running", display=display, java_pid=shutter.pid, xvfb_pid=xvfb.pid, recorder_pid=recorder.pid, openbox_pid=wm.pid, inherited_cpu_affinity=cpus)
            (output / "session.json").write_text(json.dumps(receipt, indent=2))
            print(json.dumps(receipt), flush=True)
            deadline = time.monotonic() + max(1, min(args.seconds, 3600))
            while time.monotonic() < deadline and not stop_file.exists() and shutter.poll() is None:
                time.sleep(0.5)
            recorder.send_signal(signal.SIGINT)
            recorder.wait(timeout=15)
            receipt["status"] = "stopped"
            receipt["shutter_exit_before_shutdown"] = shutter.poll()
        finally:
            for process in reversed(processes):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
            receipt["closed_at_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
            receipt["owned_processes_closed"] = all(process.poll() is not None for process in processes)
            (output / "session.json").write_text(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
