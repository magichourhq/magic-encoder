#!/usr/bin/env python3
"""Validate one exact archive in new network-disabled Ubuntu containers.

Native XCB and direct PID1/parent-only interruption proofs are separate checks.
SPDX-License-Identifier: GPL-3.0-or-later
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid
import zipfile

try:
    from .package_identity import digest, identity_digest, path_identity, real_path, reserve_roots, tree_identity, validate_archive
except ImportError:
    from package_identity import digest, identity_digest, path_identity, real_path, reserve_roots, tree_identity, validate_archive

ROOT=Path(__file__).resolve().parents[1]
IMAGE='sha256:cd04f18ea6639206fcecf4c148bde909cd08098e1d0569117c2af59242059558'
PACKAGE='magic-encoder-0.1.0-linux-aarch64'


def utc():return datetime.now(timezone.utc).isoformat()


def container_prefix(image,uid):
    if uid<=0:raise RuntimeError('The clean runtime check requires a non-root UID')
    if not re.fullmatch(r'sha256:[0-9a-f]{64}',image):raise RuntimeError('Use a full immutable local image ID')
    return ['docker','run','--rm','--pull','never','--network','none','--read-only',
            '--cap-drop','ALL','--security-opt','no-new-privileges','--user',f'{uid}:{os.getgid()}',
            '--tmpfs','/tmp:rw,exec,size=2147483648','--env','LANG=C.UTF-8',
            '--env','HOME=/tmp/New user é','--env','XDG_RUNTIME_DIR=/tmp/runtime',
            '--env','XDG_CACHE_HOME=/tmp/New user é/.cache','--env','QT_QPA_PLATFORM=offscreen']


def check_zip(path):
    with zipfile.ZipFile(path) as archive:
        names=archive.namelist()
        if len(names)!=len(set(names)) or archive.testzip() is not None:
            raise RuntimeError('Delivery ZIP member/CRC check failed')
        manifest=json.loads(archive.read('manifest.json'))
        expected={'manifest.json'}
        members=[]
        for item in manifest['entries']:
            pairs=((item['output'],'output_sha256'),(str(Path(item['output']).with_suffix('.srt')),'caption_sha256'))
            for name,field in pairs:
                if not item.get(field):continue
                expected.add(name)
                checksum=hashlib.sha256()
                with archive.open(name) as stream:
                    for block in iter(lambda:stream.read(1024*1024),b''):checksum.update(block)
                if checksum.hexdigest()!=item[field]:
                    raise RuntimeError(f'ZIP member differs from its own manifest: {name}')
                members.append({'path':name,'sha256':checksum.hexdigest()})
        if set(names)!=expected:raise RuntimeError('Delivery ZIP has missing or extra members')
        return {'ok':True,'members':members,'manifest_entries':len(manifest['entries']),
                'package_scope':manifest.get('package_scope'),'sha256':digest(path)}


def validate_results(results):
    names=('inspection','export','verify','package','preset-save','preset-list','preset-export','named-export','named-verify')
    values={name:json.loads((results/(name+'.json')).read_text()) for name in names}
    exported,verified=values['export'],values['verify']
    if not (exported.get('all_complete') and len(exported.get('entries',[]))==12
            and all(item.get('status')=='complete' for item in exported['entries'])
            and verified.get('ok') and verified.get('items_ok') and verified.get('folder_ready')
            and len(verified.get('results',[]))==12 and all(item.get('ok') for item in verified['results'])
            and values['package'].get('ok')):
        raise RuntimeError('Offline commands did not produce twelve complete fresh-checked outputs and a package')
    inspected=values['inspection'].get('files',[])
    if len(inspected)!=6 or any('error' in item for item in inspected):
        raise RuntimeError('Frozen inspection did not inspect all six original source files')
    saved=values['preset-save']['preset']
    expected=json.loads((results/'authored-preset.json').read_text())
    if len(saved)!=17 or {k:v for k,v in saved.items() if k not in ('id','name')}!={k:v for k,v in expected.items() if k not in ('id','name')}:
        raise RuntimeError('Frozen saved preset changed a delivery requirement')
    if values['preset-list']['presets']!=[saved] or values['preset-export']['preset']!=saved:
        raise RuntimeError('Fresh frozen processes did not reuse the full saved preset')
    named=values['named-export']
    if not (named.get('all_complete') and len(named.get('entries',[]))==1 and named['entries'][0]['preset']==saved
            and values['named-verify'].get('ok') and all(item.get('ok') for item in values['named-verify']['results'])):
        raise RuntimeError('Frozen saved-preset export/fresh check did not pass')
    return {'all_twelve_outputs_freshly_checked':True,'full_saved_preset_reused_in_fresh_processes':True,
            'zip':check_zip(results/'Delivery é'/'包'/'delivery.zip'),'saved_preset':saved}


PREPARATION=r'''set -eu
. /etc/os-release
test "$ID" = ubuntu
test "$VERSION_ID" = 24.04
test "$(id -u)" -ne 0
mkdir -p '/work/Bundle é 新' '/work/Original clips é 素材' '/work/One clip'
tar --no-same-owner -xzf /input/package.tar.gz -C '/work/Bundle é 新'
cp -p '/work/Bundle é 新/magic-encoder-0.1.0-linux-aarch64/fixtures/campaign/'* '/work/Original clips é 素材/'
cp -p '/work/Original clips é 素材/06_unchanged.mp4' '/work/Original clips é 素材/06_unchanged.srt' '/work/One clip/'
find '/work/Bundle é 新' '/work/Original clips é 素材' '/work/One clip' -type f -exec chmod a-w {} +
find '/work/Bundle é 新' '/work/Original clips é 素材' '/work/One clip' -type d -exec chmod a-w {} +
cat /etc/os-release > /work/container-os-release.txt
id -u > /work/container-uid.txt
'''

RUNTIME=r'''set -eu
. /etc/os-release
test "$ID" = ubuntu
test "$VERSION_ID" = 24.04
test "$(id -u)" -ne 0
mkdir -p "$HOME" "$XDG_RUNTIME_DIR"
chmod 700 "$XDG_RUNTIME_DIR"
cd "$HOME"
APP='/app/Magic Hour é/新 runtime/MagicEncoder'
FIXTURES='/app/Magic Hour é/新 runtime/fixtures'
(cd '/app/Magic Hour é/新 runtime' && sha256sum --status -c SHA256SUMS)
"$APP" --version > /output/version.txt 2> /output/version.stderr
"$APP" --smoke-test > /output/gui-smoke.txt 2> /output/gui-smoke.stderr
"$APP" inspect '/sources/Original clips é/素材' --json > /output/inspection.json 2> /output/inspection.stderr
"$APP" export --source '/sources/Original clips é/素材' --project '/output/Delivery é/包' --preset reels --preset linkedin --approve-fixes --adjustments "$FIXTURES/approved-adjustments.json" > /output/export.json 2> /output/export.stderr
"$APP" verify --project '/output/Delivery é/包' > /output/verify.json 2> /output/verify.stderr
"$APP" package --project '/output/Delivery é/包' > /output/package.json 2> /output/package.stderr
"$APP" preset save --preset-file /output/authored-preset.json --name 'Offline saved copy' > /output/preset-save.json 2> /output/preset-save.stderr
"$APP" preset list > /output/preset-list.json 2> /output/preset-list.stderr
SAVED_ID=$(sed -n 's/^[[:space:]]*"id": "\([^"]*\)",*$/\1/p' /output/preset-save.json)
test -n "$SAVED_ID"
"$APP" preset export "$SAVED_ID" --output /output/reused.magic-preset.json > /output/preset-export.json 2> /output/preset-export.stderr
"$APP" export --source '/sources/One clip' --project '/output/Named delivery' --saved-preset "$SAVED_ID" --approve-fixes > /output/named-export.json 2> /output/named-export.stderr
"$APP" verify --project '/output/Named delivery' > /output/named-verify.json 2> /output/named-verify.stderr
cp -a "$HOME/.local/share/magic-encoder/presets" /output/saved-user-presets
(cd '/app/Magic Hour é/新 runtime' && sha256sum --status -c SHA256SUMS)
'''


def run_check(archive,output,image_name,uid):
    archive=real_path(archive)
    if not archive.is_file():raise RuntimeError('Choose a regular local package archive')
    output=reserve_roots([output])[0]
    archive_before=path_identity(archive)
    receipt={'schema_version':2,'started_utc':utc(),'archive':str(archive),
             'archive_sha256':archive_before['sha256'],'archive_identity_before':archive_before,
             'tester_sha256':digest(Path(__file__)),'complete':False,'returncode':None,
             'network':'none','read_only_root':True,'read_only_bundle':True,'host_venv_mounted':False,
             'runtime_uid':uid,'commands':[],'scope':'Exact-archive offline runtime and CLI-preset proof. Native XCB and PID1 recovery are separate.'}
    run_id=uuid.uuid4().hex
    receipt['run_id']=run_id
    started=time.monotonic()
    result_code=2
    bundle=None;originals=None
    results=output/'results';results.mkdir()
    (output/'ownership.json').write_text(json.dumps({'creator_pid':os.getpid(),'started_utc':receipt['started_utc'],'archive_sha256':archive_before['sha256']},indent=2)+'\n')
    def run(command,name,timeout=600):
        cidfile=None
        if command[:2]==['docker','run']:
            cidfile=output/(name+'.cid')
            command=[*command[:2],'--cidfile',str(cidfile),*command[2:]]
        receipt['commands'].append(command)
        try:
            with (output/(name+'.log')).open('x') as log:
                result=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=timeout)
        finally:
            if cidfile is not None and cidfile.exists():
                container=cidfile.read_text().strip()
                if not re.fullmatch(r'[0-9a-f]{64}',container):raise RuntimeError('Invalid owned container receipt')
                state=subprocess.run(['docker','container','inspect',container],capture_output=True,text=True,timeout=15)
                if state.returncode==0:
                    current=json.loads(state.stdout)[0]
                    if current['Config'].get('Labels',{}).get('magic-encoder.offline-run')!=run_id:
                        raise RuntimeError('Owned container identity does not match this validation run')
                    if current['State']['Running']:
                        stopped=subprocess.run(['docker','kill',container],capture_output=True,text=True,timeout=15)
                        receipt.setdefault('owned_container_cleanup',[]).append({'container':container,'returncode':stopped.returncode,'stdout':stopped.stdout,'stderr':stopped.stderr})
                        if stopped.returncode:raise RuntimeError('Could not stop the exact owned offline container')
        receipt['returncode']=result.returncode
        if result.returncode:raise RuntimeError(f'{name} exited {result.returncode}; inspect its retained log')
        return result
    try:
        validate_archive(archive,expected_root=PACKAGE)
        inspected=subprocess.run(['docker','image','inspect',image_name],capture_output=True,text=True,timeout=30)
        (output/'image-inspect.stdout').write_text(inspected.stdout)
        (output/'image-inspect.stderr').write_text(inspected.stderr)
        if inspected.returncode:raise RuntimeError('The requested immutable local offline image is unavailable')
        image=json.loads(inspected.stdout)[0]
        if image['Architecture']!='arm64' or image['Os']!='linux':raise RuntimeError('Expected a Linux ARM64 image')
        prefix=container_prefix(image['Id'],uid)+['--label','magic-encoder.offline-run='+run_id]
        receipt.update(image_id=image['Id'],image_architecture=image['Architecture'])
        prepare=prefix+['--mount',f'type=bind,source={archive},target=/input/package.tar.gz,readonly',
                        '--mount',f'type=bind,source={output},target=/work',image['Id'],'/bin/sh','-c',PREPARATION]
        run(prepare,'prepare',180)
        bundle=output/'Bundle é 新'/PACKAGE
        originals=output/'Original clips é 素材'
        before=tree_identity(bundle)
        source_before=tree_identity(originals)
        receipt['bundle_identity_before']={'sha256':identity_digest(before),'files':before}
        receipt['originals_identity_before']={'sha256':identity_digest(source_before),'files':source_before}
        authored={'id':'offline-authored','name':'Offline authored full contract','width':180,'height':320,'fps':25.0,
                  'duration_seconds':4.0,'min_duration':1.234567891,'max_duration':599.987654321,'crf':17,
                  'audio_bitrate':192123,'sample_rate':32000,'channels':1,'max_peak_dbfs':-3.234567891,
                  'fit':'crop','require_captions':True,'min_bytes':321,'max_bytes':99999999999}
        (results/'authored-preset.json').write_text(json.dumps(authored,indent=2)+'\n')
        command=prefix+['--mount',f'type=bind,source={bundle},target=/app/Magic Hour é/新 runtime,readonly',
                        '--mount',f'type=bind,source={originals},target=/sources/Original clips é/素材,readonly',
                        '--mount',f'type=bind,source={output/"One clip"},target=/sources/One clip,readonly',
                        '--mount',f'type=bind,source={results},target=/output',image['Id'],'/bin/sh','-c',RUNTIME]
        run(command,'runtime')
        receipt['semantic_checks']=validate_results(results)
        stderr={path.name:{'bytes':path.stat().st_size,'text':path.read_text(errors='replace')} for path in sorted(results.glob('*.stderr'))}
        receipt['stderr_observations']=stderr
        if any(item['bytes'] for item in stderr.values()):raise RuntimeError('A runtime command wrote stderr; inspect the exact retained observation')
        checker=[sys.executable,str(ROOT/'scripts/check_campaign_delivery.py'),'--truth',str(bundle/'fixtures/truth.json'),
                 '--spec',str(bundle/'fixtures/spec.json'),'--sources',str(originals),
                 '--magic-manifest',str(results/'Delivery é'/'包'/'delivery/manifest.json'),
                 '--second-ffmpeg',str(ROOT/'vendor/bin/ffmpeg'),'--second-ffprobe',str(ROOT/'vendor/bin/ffprobe'),
                 '--report',str(results/'independent-campaign.json')]
        run(checker,'independent-campaign',240)
        receipt['independent_check']={'report':'results/independent-campaign.json','sha256':digest(results/'independent-campaign.json')}
        if tree_identity(bundle)!=before or tree_identity(originals)!=source_before:
            raise RuntimeError('The readonly bundle or original file identity changed')
        receipt.update(bundle_unchanged=True,originals_unchanged=True,complete=True)
        result_code=0
    except BaseException as exc:
        receipt['error']=f'{type(exc).__name__}: {exc}'
        if isinstance(exc,KeyboardInterrupt):result_code=130
    finally:
        try:
            after=path_identity(archive)
            receipt['archive_identity_after']=after
            receipt['archive_unchanged']=after==archive_before
            if not receipt['archive_unchanged']:
                receipt.update(complete=False,error='The exact archive identity changed during testing')
                result_code=2
            if bundle is not None and bundle.exists():receipt['bundle_identity_after']={'files':tree_identity(bundle)}
            if originals is not None and originals.exists():receipt['originals_identity_after']={'files':tree_identity(originals)}
            files=tree_identity(output)
            receipt['outputs']=[{'file':item['path'],'sha256':item['sha256'],'bytes':item['bytes']} for item in files if item['type']=='file' and item['path']!='receipt.json']
        except BaseException as exc:
            receipt.update(complete=False,finalizer_error=f'{type(exc).__name__}: {exc}')
            result_code=2
        receipt.update(finished_utc=utc(),elapsed_seconds=time.monotonic()-started,status='passed' if receipt['complete'] else 'failed')
        (output/'receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'complete':receipt['complete'],'returncode':receipt['returncode'],'receipt':str(output/'receipt.json')},indent=2))
    return result_code


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive',type=Path,required=True)
    parser.add_argument('--image',default=IMAGE,help='Full immutable existing local image ID; never pulled')
    parser.add_argument('--label',default='runtime')
    parser.add_argument('--output',type=Path,help='Fresh exclusive validation directory')
    parser.add_argument('--uid',type=int,default=os.getuid())
    args=parser.parse_args(argv)
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}',args.label):
        parser.error('Use a short label containing letters, numbers, underscores or hyphens')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+str(os.getpid())+'-'+uuid.uuid4().hex[:8]
    output=args.output or ROOT/'evidence/offline-install'/(stamp+'-'+args.label)
    try:return run_check(args.archive,output,args.image,args.uid)
    except (OSError,RuntimeError,ValueError) as exc:
        print(json.dumps({'complete':False,'error':f'{type(exc).__name__}: {exc}'}),file=sys.stderr)
        return 2


if __name__=='__main__':raise SystemExit(main())
