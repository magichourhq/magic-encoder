"""Real protected media launches and isolated parent-only inspection death."""
from __future__ import annotations
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import unittest

from magic_encoder import core

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform.startswith("linux"), "Protected media execution currently requires Linux")
class OwnedToolTests(unittest.TestCase):
    def run_retained_probe(self, script, prefix, timeout):
        """Keep failed crash evidence; bound cleanup to this probe's session."""
        temporary = Path(tempfile.mkdtemp(prefix=prefix))
        arguments = [sys.executable, str(ROOT / "scripts" / script),
                     "--expect-fixed", "--output", str(temporary)]
        process = subprocess.Popen(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, start_new_session=True)
        expired = False
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            expired = True
            # The unreaped direct child still owns this fresh session ID.
            # Kill its group before reaping it, including a stopped probe owner.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout, stderr = process.communicate(timeout=20)
        (temporary / "driver.stdout").write_text(stdout)
        (temporary / "driver.stderr").write_text(stderr)
        self.assertFalse(expired, f"Probe timed out; evidence retained at {temporary}\n{stdout}{stderr}")
        self.assertEqual(process.returncode, 0,
                         f"Probe evidence retained at {temporary}\n{stdout}{stderr}")
        return temporary, stdout

    def test_identity_is_captured_in_the_actual_spawning_thread_and_overwrites_stale_fields(self):
        stale = {"MAGIC_ENCODER_EXPECTED_PARENT_PID": "99999999", "ORDINARY_SETTING": "keep"}
        observed = []
        def worker():
            environment = core.child_environment(stale)
            observed.append((threading.get_native_id(), environment))
        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        tid, environment = observed[0]
        self.assertEqual(environment["MAGIC_ENCODER_EXPECTED_PARENT_PID"], str(os.getpid()))
        self.assertEqual(environment["MAGIC_ENCODER_EXPECTED_CREATOR_TID"], str(tid))
        self.assertEqual(environment["ORDINARY_SETTING"], "keep")
        self.assertEqual(stale["MAGIC_ENCODER_EXPECTED_PARENT_PID"], "99999999")

    def test_actual_worker_spawn_matches_direct_ffprobe_bytes(self):
        tools = core.LocalTools()
        direct = subprocess.run([tools.tool("ffprobe"), "-version"], check=True, capture_output=True, timeout=15)
        observed = []
        def worker():
            process = tools.popen("ffprobe", ["-version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                stdout, stderr = process.communicate(timeout=15)
                observed.append((process.returncode, stdout, stderr))
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                process.stdout.close()
                process.stderr.close()
        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(20)
        self.assertFalse(thread.is_alive())
        self.assertEqual(observed, [(0, direct.stdout, direct.stderr)])

    def test_explicit_missing_or_privileged_helper_cannot_fall_back(self):
        with tempfile.TemporaryDirectory(prefix="magic-encoder-helper-guard-") as temporary:
            base = Path(temporary)
            with self.assertRaisesRegex(core.EncoderError, "build_owned_tool.py"):
                core.LocalTools(launcher=str(base / "missing"))
            helper = base / "privileged-helper"
            shutil.copyfile(ROOT / "vendor/bin/magic-encoder-owned-tool", helper)
            helper.chmod(0o4755)
            with self.assertRaisesRegex(core.EncoderError, "Privileged"):
                core.LocalTools(launcher=str(helper))

    def test_launcher_override_and_python_preexec_are_refused(self):
        tools = core.LocalTools()
        for arguments in ({"executable": tools.tool("ffprobe")}, {"shell": True}, {"preexec_fn": lambda: None}):
            with self.subTest(arguments=list(arguments)):
                with self.assertRaises(core.EncoderError):
                    tools.popen("ffprobe", ["-version"], **arguments)

    def test_real_video_audio_timeline_and_pcm_children_die_with_only_the_owner_killed(self):
        temporary, stdout = self.run_retained_probe(
            "prove_owned_inspection.py", "magic-encoder-owned-inspection-", 180)
        summary = json.loads(stdout.splitlines()[-1])
        receipt = json.loads(Path(summary["receipt"]).read_text())
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(len(receipt["cases"]), 3)
        for case in receipt["cases"]:
            self.assertTrue(case["child_died_without_cleanup_signal"], case)
            self.assertFalse(case["cleanup_signal_required"], case)
            self.assertGreater(case["barrier"]["actual_stdout_bytes_available"], 0)
        self.assertEqual(receipt["source_before"], receipt["source_after"])
        shutil.rmtree(temporary)

    def test_six_real_commit_barriers_resume_without_rewriting_successful_outputs(self):
        temporary, stdout = self.run_retained_probe(
            "prove_commit_boundaries.py", "magic-encoder-commit-barriers-", 300)
        summary = json.loads(stdout.splitlines()[-1])
        receipt = json.loads(Path(summary["receipt"]).read_text())
        self.assertEqual(receipt["result"], "completed")
        self.assertTrue(receipt["shipping_inputs_unchanged"])
        self.assertEqual(len(receipt["cases"]), 6)
        for case in receipt["cases"]:
            self.assertEqual(case["result"], "completed")
        shutil.rmtree(temporary)
