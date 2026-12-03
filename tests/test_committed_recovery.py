"""Committed identities, stage ownership and preservation through real retries."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
import uuid

from magic_encoder import core

ROOT = Path(__file__).resolve().parents[1]


def identity(path):
    path = Path(path)
    info = path.lstat()
    if path.is_symlink():
        return {"symlink": os.readlink(path), "mtime_ns": info.st_mtime_ns}
    return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "mtime_ns": info.st_mtime_ns}


def artifacts(job):
    output = Path(job["output"])
    return {str(path): identity(path) for path in (output, output.with_suffix(".srt"), output.parent / "receipt.json")
            if os.path.lexists(path)}


class CommittedRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="magic-encoder-committed-")
        self.base = Path(self.temporary.name)
        self.sources = self.base / "sources"
        self.sources.mkdir()
        for name in ("first", "second"):
            for suffix in (".mp4", ".srt"):
                shutil.copy2(ROOT / "fixtures/campaign" / ("06_unchanged" + suffix), self.sources / (name + suffix))
        self.originals = {str(path): identity(path) for path in self.sources.iterdir()}

    def tearDown(self):
        self.assertEqual({str(path): identity(path) for path in self.sources.iterdir()}, self.originals)
        self.temporary.cleanup()

    def export(self, project):
        with core.EncoderSession(project) as session:
            session.import_folder(self.sources, [core.Preset()])
            session.approve()
            session.run()
            jobs = session.jobs()
            self.assertEqual([job["status"] for job in jobs], ["complete", "complete"])
            return jobs

    def test_unchanged_completed_payload_and_artifacts_are_not_rewritten_on_reopen_after_fresh_check(self):
        project = self.base / "valid"
        self.export(project)
        with core.EncoderSession(project) as session:
            self.assertTrue(session.verify_delivery().get("items_ok", True))
            before = session.jobs()
            saved = [artifacts(job) for job in before]
        with core.EncoderSession(project) as session:
            self.assertEqual(session.jobs(), before)
            self.assertEqual([artifacts(job) for job in session.jobs()], saved)

    def test_each_damaged_row_fails_alone_and_retry_preserves_occupied_outputs(self):
        for kind in ("media", "caption", "missing-media", "media-symlink", "parent-symlink",
                     "receipt-symlink", "receipt-changed", "receipt-missing", "receipt-duplicates",
                     "receipt-nonfinite", "receipt-oversize"):
            with self.subTest(kind=kind):
                project = self.base / kind
                jobs = self.export(project)
                bad, good = jobs
                output = Path(bad["output"])
                receipt = output.parent / "receipt.json"
                detached = None
                if kind == "media":
                    with output.open("ab") as stream:
                        stream.write(b"altered trailing bytes")
                elif kind == "caption":
                    output.with_suffix(".srt").write_text("1\n00:00:00,100 --> 00:00:00,200\nCHANGED\n", encoding="utf-8")
                elif kind in {"missing-media", "media-symlink"}:
                    detached = self.base / (kind + "-retained.mp4")
                    output.rename(detached)
                    if kind == "media-symlink":
                        output.symlink_to(detached)
                elif kind == "parent-symlink":
                    detached = self.base / "detached-job"
                    output.parent.rename(detached)
                    output.parent.symlink_to(detached, target_is_directory=True)
                elif kind == "receipt-symlink":
                    detached = self.base / "retained-receipt.json"
                    receipt.rename(detached)
                    receipt.symlink_to(detached)
                elif kind == "receipt-changed":
                    body = json.loads(receipt.read_text())
                    body["output_sha256"] = "0" * 64
                    receipt.write_text(json.dumps(body), encoding="utf-8")
                elif kind == "receipt-missing":
                    detached = self.base / "missing-retained-receipt.json"
                    receipt.rename(detached)
                elif kind == "receipt-duplicates":
                    body = receipt.read_text()
                    receipt.write_text('{"job_id":"foreign",' + body.lstrip()[1:], encoding="utf-8")
                elif kind == "receipt-nonfinite":
                    receipt.write_text('{"nonfinite":NaN}', encoding="utf-8")
                elif kind == "receipt-oversize":
                    receipt.write_bytes(b" " * (2 * 1024 * 1024 + 1))
                good_before = artifacts(good)
                old_before = artifacts(bad)
                link_before = identity(output.parent) if output.parent.is_symlink() else None
                detached_before = identity(detached) if detached is not None and detached.is_file() else None
                with core.EncoderSession(project) as session:
                    reopened = session.jobs()
                    self.assertEqual([job["status"] for job in reopened], ["failed", "complete"])
                    self.assertFalse(reopened[0]["verification"]["ok"])
                    self.assertEqual(reopened[1], good)
                    self.assertEqual(artifacts(good), good_before)
                    session.retry(bad["id"])
                    retried = session.jobs()[0]
                    self.assertNotEqual(retried["output_relative"], bad["output_relative"])
                    self.assertIn(bad["output_relative"], retried["retained_prior_outputs"])
                    session.run()
                    self.assertEqual([job["status"] for job in session.jobs()], ["complete", "complete"])
                    result = session.verify_delivery()
                    self.assertTrue(result.get("items_ok", result["ok"]))
                self.assertEqual(artifacts(bad), old_before)
                self.assertEqual(artifacts(good), good_before)
                if link_before is not None:
                    self.assertEqual(identity(output.parent), link_before)
                if detached_before is not None:
                    self.assertEqual(identity(detached), detached_before)

    def test_checked_stage_and_matching_attempt_are_retired_while_foreign_stages_survive(self):
        project = self.base / "staging"
        jobs = self.export(project)
        job = jobs[0]
        output = Path(job["output"])
        with core.EncoderSession(project) as session:
            checked = session.staging_dir / (job["id"] + "-" + uuid.uuid4().hex)
            shutil.copytree(output.parent, checked)
            attempt = session.staging_dir / (job["id"] + "-" + uuid.uuid4().hex)
            attempt.mkdir()
            core.atomic_json(attempt / "attempt.json", {"job_id": job["id"], "source_sha256": job["inspection"]["sha256"]})
            (attempt / "partial.mp4").write_bytes(b"app-owned partial")
            foreign = session.staging_dir / (job["id"] + "-" + uuid.uuid4().hex)
            foreign.mkdir()
            core.atomic_json(foreign / "attempt.json", {"job_id": job["id"], "source_sha256": "0" * 64})
            sentinel = foreign / "sentinel"
            sentinel.write_bytes(b"foreign stage must survive")
            outside = self.base / "detached-stage"
            outside.mkdir()
            outside_sentinel = outside / "sentinel"
            outside_sentinel.write_bytes(b"symlink target must survive")
            linked = session.staging_dir / (job["id"] + "-" + uuid.uuid4().hex)
            linked.symlink_to(outside, target_is_directory=True)
            protected = {str(path): identity(path) for path in (sentinel, outside_sentinel, linked)}
            with output.open("ab") as stream:
                stream.write(b"force retry after genuine commit")
            session.verify_delivery()
            session.retry(job["id"])
            session.run()
            self.assertEqual(session.jobs()[0]["status"], "complete")
            self.assertFalse(checked.exists())
            self.assertFalse(attempt.exists())
            self.assertEqual({str(path): identity(path) for path in (sentinel, outside_sentinel, linked)}, protected)
