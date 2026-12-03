#!/usr/bin/env python3
"""Rebuild bundled local-only FFmpeg/x264 from retained exact upstream sources.

Build tools: Python3.12+, GCC, GNU make, pkg-config, binutils and libc headers.
No downloads. Source hashes must match licenses/source-provenance.json.
"""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
import time

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / '.build' / 'media'
PREFIX = BUILD / 'prefix'
OUT = ROOT / 'vendor' / 'bin'
EVIDENCE = ROOT / 'evidence' / 'media-build'
X264_REV = 'b35605ace3ddf7c1a5d67a2eb553f034aef41d55'
FFMPEG = '8.0.1'


def utc() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    BUILD.mkdir(parents=True, exist_ok=True)
    sources = json.loads((ROOT / 'licenses/source-provenance.json').read_text())['archives']
    archives = {x['file']: x for x in sources}
    names = [f'x264-{X264_REV}.tar.bz2', f'ffmpeg-{FFMPEG}.tar.xz']
    for name in names:
        archive = ROOT / 'vendor/sources' / name
        if sha(archive) != archives[name]['sha256']:
            raise SystemExit(f'Source checksum mismatch: {name}')
        target = BUILD / name.removesuffix('.tar.bz2').removesuffix('.tar.xz')
        if not target.exists():
            with tarfile.open(archive) as tar:
                tar.extractall(BUILD, filter='data')
    log = (EVIDENCE / 'build.log').open('a', buffering=1)
    previous_path = EVIDENCE / 'receipt.json'
    previous = json.loads(previous_path.read_text()) if previous_path.exists() else {}
    receipt = {'started_utc': utc(), 'platform': platform.platform(), 'machine': platform.machine(),
               'max_make_jobs': 2, 'sources': [archives[n] for n in names], 'commands': []}
    env = dict(os.environ, PKG_CONFIG_PATH=str(PREFIX / 'lib/pkgconfig'))
    def run(args: list[str], cwd: Path) -> None:
        record = {'args': args, 'cwd': str(cwd), 'started_utc': utc()}
        if args[0] == './configure':
            cached = next((x for x in previous.get('commands', []) if x.get('args') == args and x.get('cwd') == str(cwd) and x.get('returncode') == 0), None)
            config = cwd / ('ffbuild/config.mak' if cwd.name.startswith('ffmpeg-') else 'config.mak')
            if cached and config.exists() and previous.get('sources') == receipt['sources']:
                record.update(finished_utc=utc(), returncode=0, reused_verified_configuration=True)
                receipt['commands'].append(record)
                (EVIDENCE / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
                return
        receipt['commands'].append(record)
        (EVIDENCE / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
        log.write('\n' + json.dumps(record) + '\n')
        log.flush()
        proc = subprocess.run(args, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT)
        record.update(finished_utc=utc(), returncode=proc.returncode)
        (EVIDENCE / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
        if proc.returncode:
            raise SystemExit(f'Build failed ({proc.returncode}), see {EVIDENCE / "build.log"}')
    x264 = BUILD / f'x264-{X264_REV}'
    ffmpeg = BUILD / f'ffmpeg-{FFMPEG}'
    run(['cc', '--version'], BUILD)
    run(['./configure', f'--prefix={PREFIX}', '--enable-static', '--enable-pic',
         '--disable-cli', '--disable-opencl'], x264)
    run(['nice', '-n', '10', 'make', '-j2'], x264)
    run(['make', 'install'], x264)
    run(['./configure', f'--prefix={PREFIX}', '--disable-autodetect', '--disable-network',
         '--disable-devices', '--disable-protocols', '--enable-protocol=file,pipe',
         '--disable-doc', '--disable-ffplay', '--disable-debug',
         '--enable-gpl', '--enable-version3', '--enable-libx264', '--disable-shared',
         '--enable-static', '--pkg-config-flags=--static',
         f'--extra-cflags=-I{PREFIX / "include"}', f'--extra-ldflags=-L{PREFIX / "lib"}'], ffmpeg)
    run(['nice', '-n', '10', 'make', '-j2'], ffmpeg)
    run(['make', 'install'], ffmpeg)
    licenses = ROOT / 'licenses/media-tools'
    licenses.mkdir(parents=True, exist_ok=True)
    for path in ffmpeg.glob('COPYING*'):
        shutil.copy2(path, licenses / path.name)
    shutil.copy2(x264 / 'COPYING', licenses / 'x264-COPYING')
    for name in ['ffmpeg', 'ffprobe']:
        staged = OUT / (name + '.new')
        shutil.copy2(PREFIX / 'bin' / name, staged)
        os.chmod(staged, 0o755)
        os.replace(staged, OUT / name)
    receipt['outputs'] = [{'file': f'vendor/bin/{n}', 'bytes': (OUT/n).stat().st_size,
                           'sha256': sha(OUT/n)} for n in ['ffmpeg', 'ffprobe']]
    for name, args in [('version', ['-version']), ('license', ['-L']), ('buildconf', ['-buildconf']),
                       ('protocols', ['-protocols']), ('encoders', ['-encoders']), ('filters', ['-filters'])]:
        proc = subprocess.run([str(OUT/'ffmpeg'), *args], capture_output=True, text=True, check=True)
        (EVIDENCE / f'{name}.txt').write_text(proc.stdout + proc.stderr)
    for binary in ['ffmpeg','ffprobe']:
        proc = subprocess.run(['ldd',str(OUT/binary)],capture_output=True,text=True,check=True)
        (EVIDENCE / f'{binary}-ldd.txt').write_text(proc.stdout+proc.stderr)
    receipt.update(finished_utc=utc(), complete=True)
    (EVIDENCE / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
    log.close()
    print(json.dumps({'complete': True, 'receipt': str(EVIDENCE/'receipt.json'), 'outputs':receipt['outputs']}))


if __name__ == '__main__':
    main()
