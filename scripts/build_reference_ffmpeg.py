#!/usr/bin/env python3
"""Rebuild the isolated reference-only FFmpeg from pinned official source.

Developer comparison helper; not called by Magic Encoder. Downloads source only
when absent, reuses existing object files and the already built x264 library,
and never changes shipping vendor/bin or vendor/sources. This corrected recipe
sets the FFmpeg version macro explicitly; the first observed baseline binary
used the parent-repository suffix documented in its retained build receipt.
"""
from pathlib import Path
import datetime as dt, hashlib, json, os, subprocess, tarfile, urllib.request
R=Path(__file__).resolve().parents[1]
B=R/'.build/reference-ffmpeg'; B.mkdir(exist_ok=True,parents=True)
E=R/'evidence/baseline-runtime'; P=B/'prefix'; X=R/'.build/media/prefix'
C='34ea6f715f243890d77e44dbd8f3e8d8887d4fb1'
A=B/('ffmpeg-'+C+'.tar.gz'); S=B/('FFmpeg-'+C)
U='https://codeload.github.com/FFmpeg/FFmpeg/tar.gz/'+C
receipt={'reference_only':True,'shipping_runtime_unchanged':True,'commit':C,'source':U,'recorded_at_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'cpu_affinity':sorted(os.sched_getaffinity(0))[:2],'make_jobs':2,'commands':[]}
os.sched_setaffinity(0,receipt['cpu_affinity'])
def save(): (E/'reference-ffmpeg-build.json').write_text(json.dumps(receipt,indent=2)+'\n')
if not A.exists():
 with urllib.request.urlopen(U,timeout=60) as src,A.open('wb') as dst:
  while c:=src.read(1048576):dst.write(c)
receipt['archive_bytes']=A.stat().st_size;receipt['archive_sha256']=hashlib.sha256(A.read_bytes()).hexdigest()
if not S.exists():
 with tarfile.open(A) as t:t.extractall(B,filter='data')
assert '"scaler"' in (S/'libswscale/options.c').read_text()
receipt['scaler_option_source_verified']=True; save()
# Pin the version macro: upstream otherwise discovers the containing app Git checkout.
env=dict(os.environ,PKG_CONFIG_PATH=str(X/'lib/pkgconfig'),revision='reference-'+C[:12])
def run(cmd):
 rec={'args':cmd,'started_at_utc':dt.datetime.now(dt.timezone.utc).isoformat()};receipt['commands'].append(rec);save()
 with (E/'reference-ffmpeg-build.log').open('a') as log:p=subprocess.run(cmd,cwd=S,env=env,stdout=log,stderr=subprocess.STDOUT)
 rec['exit_code']=p.returncode;rec['finished_at_utc']=dt.datetime.now(dt.timezone.utc).isoformat();save()
 if p.returncode:raise SystemExit(p.returncode)
conf=['./configure','--prefix='+str(P),'--disable-autodetect','--disable-network','--disable-devices','--disable-doc','--disable-ffplay','--disable-debug','--enable-gpl','--enable-version3','--enable-libx264','--disable-shared','--enable-static','--pkg-config-flags=--static','--extra-cflags=-I'+str(X/'include'),'--extra-ldflags=-L'+str(X/'lib'),'--disable-everything','--enable-ffmpeg','--enable-ffprobe','--enable-protocol=file,pipe','--enable-decoder=h264,aac,pcm_s16le,rawvideo,png,mjpeg','--enable-encoder=libx264,aac,pcm_s16le,rawvideo,ppm','--enable-parser=h264,aac','--enable-demuxer=mov,matroska,wav,image2','--enable-muxer=mp4,mov,null,image2,image2pipe,rawvideo,wav','--enable-filter=scale,pad,fps,setpts,anull,format,aresample,transpose,split,null,trim,atrim,asetpts,volume,aformat,concat,showwavespic,color,setsar,setdar,hwdownload','--enable-bsf=aac_adtstoasc,h264_mp4toannexb,extract_extradata']
if not (S/'ffbuild/config.mak').exists():run(conf)
else:receipt['reused_existing_configuration']=True;save()
run(['nice','-n','10','make','-j2'])
run(['make','install'])
receipt['outputs']=[]
for name in ['ffmpeg','ffprobe']:
 f=P/'bin'/name;receipt['outputs'].append({'file':str(f),'bytes':f.stat().st_size,'sha256':hashlib.sha256(f.read_bytes()).hexdigest()})
 v=subprocess.run([str(f),'-version'],capture_output=True,text=True,check=True);(E/('reference-'+name+'-version.txt')).write_text(v.stdout+v.stderr)
receipt['complete']=True;receipt['finished_at_utc']=dt.datetime.now(dt.timezone.utc).isoformat();save();print(json.dumps(receipt['outputs']))
