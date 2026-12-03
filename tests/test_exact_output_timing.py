"""Real integer-PTS output counts and endpoint checks, with independent decoders."""
from __future__ import annotations

import copy
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / 'magic_encoder').is_dir())
sys.path.insert(0, str(ROOT))
from magic_encoder import core


def media(args):
    result = subprocess.run([str(arg) for arg in args], stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=90)
    if result.returncode or result.stderr.strip():
        raise AssertionError(f'Media failed ({result.returncode}): {args!r}\n{result.stderr}')
    return result.stdout


def identity(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


@unittest.skipUnless(int(os.environ.get('MAGIC_ENCODER_TEST_PHASE', '3')) >= 3, 'Exact output count/timing checks, hours 8–12')
class ExactOutputTimingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
            raise unittest.SkipTest('Independent local FFmpeg/ffprobe required')
        cls.workspace = tempfile.TemporaryDirectory(prefix='magic-encoder-exact-output-')
        cls.base = Path(cls.workspace.name)
        cls.tools = core.LocalTools()
        cls.sources = {}
        for name, rate, count, bitrate in (('two_hundred', 60, 200, 192000),
                                          ('two_hundred_one', 60, 201, 192000),
                                          ('one_ninety_nine', 60, 199, 192000),
                                          ('hundred', 30, 100, 192000),
                                          ('hundred_low_audio', 30, 100, 96000)):
            directory = cls.base / name
            directory.mkdir()
            video = directory / 'video-only.mp4'
            target = directory / 'campaign.mp4'
            media(['ffmpeg', '-v', 'error', '-nostdin', '-n', '-threads', '2', '-filter_threads', '1',
                   '-f', 'lavfi', '-i', f'testsrc2=size=64x64:rate={rate}', '-frames:v', count,
                   '-an', '-c:v', 'libx264', '-threads:v', '2', '-preset', 'ultrafast', '-bf', '0',
                   '-pix_fmt', 'yuv420p', '-video_track_timescale', '90000', video])
            media(['ffmpeg', '-v', 'error', '-nostdin', '-n', '-threads', '2', '-i', video,
                   '-f', 'lavfi', '-i', f'sine=frequency=523:sample_rate=48000:duration={count / rate:.12f}',
                   '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy', '-c:a', 'aac', '-threads:a', '2',
                   '-b:a', bitrate, '-ar', '48000', '-ac', '2', '-video_track_timescale', '90000',
                   '-movflags', '+faststart', target])
            video.unlink()
            target.with_suffix('.srt').write_bytes(b'1\r\n00:00:00,200 --> 00:00:02,000\r\nAuthored exact timing fixture\r\n')
            cls.sources[name] = target
        for name in ('hundred', 'hundred_low_audio'):
            directory = cls.base / (name + '_plus_1ms')
            directory.mkdir()
            source, target = cls.sources[name], directory / 'campaign.mp4'
            media(['ffmpeg', '-v', 'error', '-nostdin', '-n', '-threads', '2', '-i', source,
                   '-map', '0:v:0', '-map', '0:a:0', '-c', 'copy', '-output_ts_offset', '0.001',
                   '-video_track_timescale', '90000', target])
            shutil.copyfile(source.with_suffix('.srt'), target.with_suffix('.srt'))
            cls.sources[name + '_plus_1ms'] = target
        directory = cls.base / 'hundred_mkv_plus_1ms'
        directory.mkdir()
        target = directory / 'campaign.mkv'
        media(['ffmpeg', '-v', 'error', '-nostdin', '-n', '-threads', '2', '-i', cls.sources['hundred'],
               '-map', '0:v:0', '-map', '0:a:0', '-c', 'copy', '-output_ts_offset', '0.001',
               '-avoid_negative_ts', 'disabled', target])
        shutil.copyfile(cls.sources['hundred'].with_suffix('.srt'), target.with_suffix('.srt'))
        cls.sources['hundred_mkv_plus_1ms'] = target

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def preset(self, rate=30, *, resize=True):
        return core.Preset(id='exact-timing', name='Exact output timing', width=96 if resize else 64,
                           height=64, fps=rate, duration_seconds=None, min_duration=1, max_duration=10)

    def export(self, name, rate=30, *, resize=True):
        source = self.sources[name]
        original = {path: identity(path) for path in (source, source.with_suffix('.srt'))}
        project = self.base / ('project-' + self._testMethodName + '-' + name)
        with core.EncoderSession(project, tools=self.tools) as session:
            row = session.import_folder(source.parent, [self.preset(rate, resize=resize)])[0]
            self.assertTrue(row['plan']['ready'], row['plan'])
            session.approve()
            session.run()
            final = session.jobs()[0]
            self.assertEqual(final['status'], 'complete', final.get('error'))
        self.assertEqual({path: identity(path) for path in original}, original)
        return final, project

    def assert_independent_count(self, path, expected):
        for probe in dict.fromkeys(('ffprobe', self.tools.tool('ffprobe'))):
            with self.subTest(decoder=probe):
                raw = json.loads(media([probe, '-v', 'error', '-threads', '2', '-select_streams', 'v:0',
                    '-show_streams', '-show_frames', '-show_entries',
                    'stream=time_base:frame=best_effort_timestamp,duration,pkt_duration', '-of', 'json', path]))
                self.assertEqual(len(raw['frames']), expected)
                ticks = [int(frame['best_effort_timestamp']) for frame in raw['frames']]
                self.assertTrue(all(b > a for a, b in zip(ticks, ticks[1:])))

    def test_fractional_eof_uses_exact_decoded_ticks_without_decimal_extra_frame(self):
        for name, expected in (('two_hundred', 100), ('two_hundred_one', 101), ('one_ninety_nine', 100)):
            with self.subTest(source=name):
                final, _ = self.export(name)
                self.assertEqual(final['plan'].get('expected_frame_count'), expected)
                self.assert_independent_count(final['output'], expected)
                self.assertTrue(final['verification']['ok'])

    def test_admitted_mp4_origin_uses_the_selected_decoders_exact_final_duration(self):
        final, _ = self.export('hundred_plus_1ms')
        self.assertTrue(final['plan']['video_encode'])
        self.assertEqual(Fraction(final['inspection']['video']['timestamps_start_exact']), Fraction(1, 1000))
        # FFprobe 6 exposes the MP4 edit-list trim in the final pkt_duration;
        # FFprobe 8 exposes the full final decoded duration. The corresponding
        # encoders really emit 100 and 101 pictures respectively. These are
        # finite independently observed oracles, not decimal-duration rounding.
        expected_by_exact_end = {Fraction(10, 3): 100, Fraction(10003, 3000): 101}
        source_end = Fraction(final['inspection']['video']['timeline_end_exact'])
        self.assertIn(source_end, expected_by_exact_end)
        expected = expected_by_exact_end[source_end]
        self.assertEqual(final['plan'].get('expected_frame_count'), expected)
        self.assertEqual(Fraction(final['plan']['expected_video_start_seconds']), 0)
        self.assert_independent_count(final['output'], expected)

    def test_coarse_one_millisecond_origin_requires_absolute_eof_on_both_stacks(self):
        final, _ = self.export('hundred_mkv_plus_1ms')
        self.assertTrue(final['plan']['video_encode'])
        video = final['inspection']['video']
        self.assertEqual(Fraction(video['timestamps_start_exact']), Fraction(1, 1000))
        self.assertEqual(Fraction(video['timeline_end_exact']), Fraction(1667, 500))
        self.assertEqual(Fraction(video['decoded_duration_exact']), Fraction(3333, 1000))
        self.assertEqual(final['plan'].get('expected_frame_count'), 101)
        self.assert_independent_count(final['output'], 101)

    def test_audio_only_transcode_preserves_original_video_count_and_endpoints(self):
        final, _ = self.export('hundred_low_audio_plus_1ms', resize=False)
        self.assertTrue(final['plan']['audio_encode'])
        self.assertFalse(final['plan']['video_encode'])
        self.assertEqual(final['plan'].get('expected_frame_count'), 100)
        self.assertEqual(Fraction(final['plan']['expected_video_start_seconds']), Fraction(1, 1000))
        self.assert_independent_count(final['output'], 100)

    def test_actual_final_packet_loss_fails_even_with_valid_target_grid(self):
        final, project = self.export('hundred', rate=25)
        unbuffered = self.base / 'all-packets-without-b-frames.mp4'
        media(['ffmpeg', '-v', 'error', '-nostdin', '-n', '-threads', '2', '-i', final['output'],
               '-map', '0:v:0', '-map', '0:a:0', '-c:v', 'libx264', '-threads:v', '2',
               '-preset', 'ultrafast', '-bf', '0', '-c:a', 'copy', unbuffered])
        self.assert_independent_count(unbuffered, 84)
        damaged = self.base / 'one-final-packet-missing.mp4'
        media(['ffmpeg', '-v', 'error', '-nostdin', '-n', '-threads', '2', '-i', unbuffered,
               '-map', '0:v:0', '-map', '0:a:0', '-c', 'copy', '-frames:v', '83', damaged])
        shutil.copyfile(Path(final['output']).with_suffix('.srt'), damaged.with_suffix('.srt'))
        self.assert_independent_count(damaged, 83)
        with core.EncoderSession(project, tools=self.tools) as session:
            check = session._check_output(damaged, final)
        self.assertFalse(check['ok'])
        self.assertTrue(any('frame count' in failure.lower() for failure in check['failures']), check)
        self.assertTrue(check['observed']['video']['constant_fps'])
        self.assertEqual(identity(Path(final['output']))[0], final['output_sha256'])

    def test_deinterlacing_retains_exact_count_and_checks_actual_progressive_frames(self):
        folder = self.base / 'interlaced-source'
        folder.mkdir()
        source = folder / 'campaign.mp4'
        media(['ffmpeg', '-v', 'error', '-nostdin', '-n', '-threads', '2', '-filter_threads', '1',
               '-f', 'lavfi', '-i', 'testsrc2=size=64x64:rate=60:duration=2',
               '-f', 'lavfi', '-i', 'sine=frequency=523:sample_rate=48000:duration=2',
               '-map', '0:v:0', '-map', '1:a:0', '-vf', 'tinterlace=interleave_top',
               '-c:v', 'libx264', '-threads:v', '2', '-preset', 'ultrafast', '-flags', '+ilme+ildct',
               '-top', '1', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-threads:a', '2',
               '-b:a', '192000', '-ar', '48000', '-ac', '2', source])
        source.with_suffix('.srt').write_bytes(b'1\n00:00:00,200 --> 00:00:01,500\nAuthored interlaced fixture\n')
        original = {path: identity(path) for path in (source, source.with_suffix('.srt'))}
        raw = json.loads(media(['ffprobe', '-v', 'error', '-threads', '2', '-select_streams', 'v:0',
                               '-show_frames', '-show_entries', 'frame=interlaced_frame', '-of', 'json', source]))
        self.assertEqual(len(raw['frames']), 60)
        self.assertTrue(any(frame.get('interlaced_frame') for frame in raw['frames']))
        with core.EncoderSession(self.base / 'interlaced-project', tools=self.tools) as session:
            row = session.import_folder(folder, [self.preset()])[0]
            self.assertTrue(row['plan']['ready'], row['plan'])
            self.assertTrue(row['plan']['video_encode'])
            self.assertEqual(row['plan'].get('expected_frame_count'), 60)
            session.approve(); session.run()
            final = session.jobs()[0]
            self.assertEqual(final['status'], 'complete', final.get('error'))
            self.assertEqual(final['verification']['observed']['video']['interlaced_frames'], 0)
            self.assert_independent_count(final['output'], 60)
        self.assertEqual({path: identity(path) for path in original}, original)

    def test_legacy_plan_without_frozen_exact_count_is_reported_unverifiable(self):
        final, project = self.export('hundred', resize=False)
        legacy = copy.deepcopy(final)
        for key in ('expected_frame_count', 'expected_video_start_seconds', 'expected_video_end_seconds'):
            legacy['plan'].pop(key, None)
        with core.EncoderSession(project, tools=self.tools) as session:
            check = session._check_output(Path(final['output']), legacy)
        self.assertFalse(check['ok'])
        self.assertTrue(any('frozen exact' in failure.lower() for failure in check['failures']), check)
        self.assertEqual(identity(Path(final['output']))[0], final['output_sha256'])


if __name__ == '__main__':
    unittest.main()
