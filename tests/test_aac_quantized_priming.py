"""Declared AAC priming must match the actual tightly bounded timestamp clock."""
import array
import copy
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from magic_encoder import core

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures/regression/quantized-aac-priming-44100"


def media(command):
    result = subprocess.run([str(v) for v in command], stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    if result.returncode or result.stderr.strip():
        raise AssertionError((command, result.returncode, result.stderr.decode(errors="replace")))
    return result.stdout


def identity(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


@unittest.skipUnless(int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3")) >= 3,
                     "Quantized AAC presentation window, hours8–12")
class QuantizedAACPrimingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="magic-encoder-aac-clock-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.tools = core.LocalTools()
        self.provenance = json.loads((FIXTURE / "provenance.json").read_text())
        self.preset = core.Preset.from_dict(self.provenance["preset"])

    def source(self):
        folder = self.base / "source"; folder.mkdir()
        for ext in (".mkv", ".srt"):
            shutil.copy2(FIXTURE / ("source" + ext), folder / ("source" + ext))
        return folder / "source.mkv"

    def imported(self, session, source):
        return session.import_folder(source.parent, [self.preset], {source.name:self.provenance["adjustments"]})[0]

    def test_actual_44100_one_ms_clock_uses_ordinary_approval_and_strict_export(self):
        source = self.source(); before = {p:identity(p) for p in (source,source.with_suffix(".srt"))}
        with core.EncoderSession(self.base / "project", self.tools) as session:
            row = self.imported(session, source)
            self.assertTrue(row["plan"]["ready"], row["plan"])
            audio = row["inspection"]["audio"]
            self.assertEqual(Fraction(audio["time_base_exact"]), Fraction(1,1000))
            self.assertEqual(Fraction(audio["timestamps_start_exact"]), Fraction(-23,1000))
            self.assertEqual(Fraction(audio["second_frame_start_exact"]), 0)
            self.assertGreater(Fraction(audio["max_timestamp_discontinuity_exact"]), Fraction(1,44100))
            self.assertLessEqual(Fraction(audio["max_timestamp_discontinuity_exact"]), Fraction(1,1000))
            window = row["plan"]["audio_priming_window"]
            self.assertEqual(window["source_time_base_seconds"], "1/1000")
            self.assertEqual(window["second_frame_start_seconds"], "0")
            self.assertEqual(Fraction(window["leading_priming_seconds"]), Fraction(23,1000))
            self.assertFalse(row["approved"]); self.assertEqual(session.approve(),1)
            session.run(); final, = session.jobs()
            self.assertEqual(final["status"], "complete", final.get("error"))
            self.assertEqual(final["verification"]["observed"]["video"]["frame_count"],136)
            self.assertTrue(final["verification"]["ok"])
            self.assertEqual(final["plan"]["audio_priming_window"],window)
            self.assertTrue(session.verify_delivery()["ok"])
            self.assertTrue(session.package_zip().is_file())
        self.assertEqual({p:identity(p) for p in before},before)

    def test_actual_one_ms_audio_shifts_are_not_declared_clock_rounding(self):
        for offset in ("-0.001","0.001"):
            with self.subTest(offset=offset):
                folder = self.base / offset;folder.mkdir(); source = folder / "source.mkv"
                media(["ffmpeg","-v","error","-nostdin","-n","-threads","2","-copyts","-i",FIXTURE / "source.mkv",
                    "-itsoffset",offset,"-i",FIXTURE / "source.mkv","-map","0:v:0","-map","1:a:0","-c","copy",
                    "-avoid_negative_ts","disabled",source])
                shutil.copy2(FIXTURE / "source.srt",source.with_suffix(".srt"))
                with core.EncoderSession(self.base / (offset + "-project"),self.tools) as session:
                    row = self.imported(session,source)
                    self.assertEqual(row["status"],"blocked",row["plan"])
                    self.assertIsNone(row["plan"]["audio_priming_window"])
                    self.assertNotEqual(Fraction(row["inspection"]["audio"]["second_frame_start_exact"]),0)
                    self.assertTrue(any(i["code"] == "audio_delivery_coverage" for i in row["plan"]["issues"]))
                    session.approve();session.run();self.assertEqual(session.jobs()[0]["attempt"],0)

    def test_coarse_clock_misrounded_first_and_nonzero_second_facts_stay_blocked(self):
        source = self.source()
        info = core.inspect_media(source,self.tools)
        for key,value in (("time_base_exact","1/100"),("timestamps_start_exact","-11/500"),
                          ("second_frame_start_exact","1/1000"),("max_timestamp_discontinuity_exact","1/500")):
            with self.subTest(key=key):
                changed = copy.deepcopy(info);changed["audio"][key] = value
                plan = core.plan_file(changed,self.preset,source.with_suffix(".srt"),self.provenance["adjustments"])
                self.assertFalse(plan["ready"])
                self.assertIsNone(plan["audio_priming_window"])

    def test_frozen_quantum_first_second_and_required_field_are_guarded_before_encoder(self):
        source = self.source();calls=[];actual=self.tools.popen
        def observe(name,arguments,**kwargs):
            if "-progress" in arguments:calls.append([name,*arguments])
            return actual(name,arguments,**kwargs)
        self.tools.popen=observe
        variants=(("missing",None),("source_time_base_seconds","1/100"),
                  ("source_start_seconds","-11/500"),("second_frame_start_seconds","1/1000"),
                  ("coarse_inspection",None))
        for key,value in variants:
            with self.subTest(key=key),core.EncoderSession(self.base / key,self.tools) as session:
                self.imported(session,source);session.approve();row=session.jobs()[0]
                if key == "missing":row["plan"]["audio_priming_window"].pop("source_time_base_seconds")
                elif key == "coarse_inspection":
                    row["inspection"]["audio"]["time_base_exact"]="1/100"
                    row["plan"]["audio_priming_window"]["source_time_base_seconds"]="1/100"
                else:row["plan"]["audio_priming_window"][key]=value
                row["approval_fingerprint"]=session._approval_fingerprint(row);session._save(row);calls.clear();session.run()
                final,=session.jobs();self.assertEqual(final["status"],"failed")
                self.assertIn("AAC priming presentation window",final["error"])
                self.assertEqual(calls,[]);self.assertFalse(Path(final["output"]).exists())

    def test_actual_44100_marker_stays_on_its_positive_timeline(self):
        folder=self.base / "marker";folder.mkdir();source=folder / "source.mkv"
        media(["ffmpeg","-v","error","-nostdin","-n","-threads","2","-filter_threads","1",
            "-f","lavfi","-i","color=c=blue:s=16x16:r=30:d=4","-f","lavfi","-i",
            "aevalsrc='if(between(t,1,1.2),0.5,0.01)*sin(2*PI*550*t)':s=44100:d=4",
            "-map","0:v:0","-map","1:a:0","-c:v","libx264","-threads:v","2","-preset","ultrafast",
            "-pix_fmt","yuv420p","-c:a","aac","-threads:a","2","-b:a","192000","-ac","2",source])
        preset=core.Preset(id="marker",width=16,height=16,duration_seconds=None,min_duration=0,max_duration=10,
            sample_rate=48000,channels=1,require_captions=False)
        with core.EncoderSession(self.base / "marker-project",self.tools) as session:
            row,=session.import_folder(folder,[preset]);self.assertTrue(row["plan"]["ready"],row["plan"])
            self.assertIsNotNone(row["plan"]["audio_priming_window"])
            session.approve();session.run();final,=session.jobs();self.assertEqual(final["status"],"complete",final.get("error"))
        def centroid(path,rate,origin):
            raw=media(["ffmpeg","-v","error","-nostdin","-copyts","-threads","2","-i",path,"-map","0:a:0",
                "-ac","1","-c:a","pcm_f32le","-f","f32le","pipe:1"])
            values=array.array("f");values.frombytes(raw);weighted=energy=0.0
            for index,sample in enumerate(values):
                time=origin+index/rate
                if .5<=time<=1.7:
                    weight=max(0,sample*sample-.0005);weighted+=time*weight;energy+=weight
            return weighted/energy
        source_center=centroid(source,44100,-.023);output_center=centroid(final["output"],48000,0)
        self.assertAlmostEqual(source_center,1.1,delta=.005)
        self.assertAlmostEqual(output_center,source_center,delta=.005)


if __name__ == "__main__":unittest.main()
