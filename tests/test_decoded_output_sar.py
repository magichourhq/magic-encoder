"""A square-pixel stream header cannot hide midstream decoded pixel-aspect changes."""
from __future__ import annotations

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


@unittest.skipUnless(int(os.environ.get('MAGIC_ENCODER_TEST_PHASE', '3')) >= 3, 'Every-frame output SAR checks, hours 8–12')
class DecodedOutputSarTests(unittest.TestCase):
    def test_actual_midstream_sar_change_is_rejected_despite_square_pixel_header(self):
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
            self.skipTest('Independent local FFmpeg/ffprobe required')
        with tempfile.TemporaryDirectory(prefix='magic-encoder-decoded-sar-') as workspace:
            root = Path(workspace)
            for name, sar, seconds in (('first', 1, 2), ('second', 2, 2), ('normal', 1, 4)):
                media(['ffmpeg', '-v', 'error', '-nostdin', '-n', '-threads', '2', '-filter_threads', '1',
                       '-f', 'lavfi', '-i', f'color=c=blue:s=160x160:r=30:d={seconds}',
                       '-vf', f'setsar={sar}', '-an', '-c:v', 'libx264', '-threads:v', '2',
                       '-preset', 'veryfast', '-pix_fmt', 'yuv420p', root / (name+'.mp4')])
            listing = root / 'join.txt'
            listing.write_text("file 'first.mp4'\nfile 'second.mp4'\n")
            media(['ffmpeg', '-v', 'error', '-nostdin', '-n', '-threads', '2', '-f', 'concat', '-safe', '0',
                   '-i', listing, '-c:v', 'copy', root / 'joined.mp4'])
            source = root / 'sources'
            source.mkdir()
            good, bad = source / 'good.mp4', root / 'candidate.mp4'
            for video, target in ((root / 'normal.mp4', good), (root / 'joined.mp4', bad)):
                media(['ffmpeg', '-v', 'error', '-nostdin', '-n', '-threads', '2', '-i', video,
                       '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=4',
                       '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy', '-c:a', 'aac', '-threads:a', '2',
                       '-b:a', '192k', '-ar', '48000', '-ac', '2', '-t', '4', target])
                target.with_suffix('.srt').write_bytes(b'1\n00:00:00,500 --> 00:00:02,000\nAuthored caption\n')
            data = bad.read_bytes()
            self.assertEqual(data.count(b'pasp'), 1)
            at = data.index(b'pasp')
            self.assertEqual(int.from_bytes(data[at-4:at], 'big'), 16)
            bad.write_bytes(data[:at]+b'free'+data[at+4:])
            originals = {path: (core.sha256(path), path.stat().st_mtime_ns)
                         for path in (good, good.with_suffix('.srt'), bad, bad.with_suffix('.srt'))}
            independent = json.loads(media(['ffprobe', '-v', 'error', '-threads', '2', '-select_streams', 'v:0',
                '-show_streams', '-show_frames', '-show_entries',
                'stream=sample_aspect_ratio:frame=sample_aspect_ratio', '-of', 'json', bad]))
            self.assertEqual(independent['streams'][0]['sample_aspect_ratio'], '1:1')
            self.assertEqual({frame['sample_aspect_ratio'] for frame in independent['frames']}, {'1:1', '2:1'})
            self.assertEqual(len(independent['frames']), 120)
            preset = core.Preset(id='decoded-sar', name='Every frame SAR', width=160, height=160, min_bytes=0)
            with core.EncoderSession(root / 'project') as session:
                row = session.import_folder(source, [preset], {'good.mp4': {'captions_reviewed': True}})[0]
                self.assertTrue(row['plan']['ready'], row['plan'])
                check = session._check_output(bad, row)
                self.assertFalse(check['ok'])
                self.assertEqual(check['observed']['video']['sample_aspect_ratio'], '1:1')
                self.assertTrue(any('square-pixel' in failure for failure in check['failures']), check)
                self.assertTrue(check['full_decode']['ok'])
            self.assertEqual({path: (core.sha256(path), path.stat().st_mtime_ns) for path in originals}, originals)


if __name__ == '__main__':
    unittest.main()
