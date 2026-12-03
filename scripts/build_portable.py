#!/usr/bin/env python3
"""Create a no-root Ubuntu24.04 ARM64 portable binary and its local source kit."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import io
from importlib import metadata
import json
import os
import platform
from pathlib import Path
import re
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import uuid

try:
    from .package_identity import identity_digest, path_identity, reserve_roots, tree_identity, validate_archive
except ImportError:
    from package_identity import identity_digest, path_identity, reserve_roots, tree_identity, validate_archive

ROOT=Path(__file__).resolve().parents[1]
VERSION='0.1.0'
PLATFORM_LIBS={'libc.so.6','libm.so.6','libpthread.so.0','libdl.so.2','librt.so.1','ld-linux-aarch64.so.1'}


def utc(): return datetime.now(timezone.utc).isoformat()
def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()
def source_inputs(base):
    """All static files actually shipped in the human-readable source kit."""
    paths=set()
    for name in ('magic_encoder','scripts','tests','docs','fixtures','licenses','vendor/debs'):
        folder=base/name
        if folder.exists():
            for path in folder.rglob('*'):
                if path.is_symlink():raise RuntimeError(f'Source-kit inputs must be regular local files or folders: {path}')
                if '__pycache__' not in path.parts and path.suffix != '.pyc' and path.is_file():
                    paths.add(path)
    for name in ('LICENSE','NOTICE.md','README.md','pyproject.toml','requirements.txt','requirements-dev.txt','.gitignore'):
        path=base/name
        if path.is_symlink():raise RuntimeError(f'Source-kit inputs must be regular local files: {path}')
        if path.exists():paths.add(path)
    paths.discard(base/'licenses/bundle-components.json')
    return [path_identity(path,relative_to=base,mtime=False) for path in sorted(paths)]

def command(args, **kwargs):
    return subprocess.run(args,check=True,text=True,**kwargs)
def elf(p):
    try:
        with p.open('rb') as f:return f.read(4)==b'\x7fELF'
    except (OSError,IsADirectoryError):return False


def package_owner(source):
    candidates=[str(source),str(source.resolve())]
    for s in list(candidates):
        if s.startswith('/lib/'):candidates.append('/usr'+s)
    for s in candidates:
        result=subprocess.run(['dpkg-query','-S',s],capture_output=True,text=True)
        if result.returncode==0:
            owners=[line.split(': ',1)[0] for line in result.stdout.splitlines() if ': ' in line and not line.startswith('diversion ')]
            if not owners:continue
            pkg=owners[0]
            fields=command(['dpkg-query','-W','-f=${Package}\t${Version}\t${source:Package}\t${source:Version}',pkg],capture_output=True).stdout.split('\t')
            return dict(zip(['package','version','source_package','source_version'],fields))
    return None


def collect_archive_notices(archive, destination):
    """Retain generic notices and every local Qt attribution license file."""
    import posixpath

    destination=Path(destination)
    destination.mkdir(parents=True,exist_ok=True)
    destination_root=destination.resolve()
    available=set()
    extracted=set()
    references=[]
    metadata_count=0

    def relative_member(member):
        path=Path(member.name)
        if path.is_absolute() or '..' in path.parts:
            raise RuntimeError(f'Unsafe source archive member: {member.name}')
        rel=Path(*path.parts[1:])
        if member.isfile() and str(rel)=='.':
            raise RuntimeError(f'Source archive file has no package root: {member.name}')
        return rel

    def write_notice(rel, data):
        target=destination/rel
        if target.is_symlink() or destination_root not in target.resolve().parents:
            raise RuntimeError(f'Unsafe notice destination: {target}')
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data)
        extracted.add(str(rel))

    with tarfile.open(archive) as source:
        for member in source:
            rel=relative_member(member)
            if not member.isfile():continue
            available.add(str(rel))
            base=rel.name.lower()
            selected='LICENSES' in rel.parts or base.startswith(('license','copying','notice')) or base=='qt_attribution.json'
            if not selected:continue
            data=source.extractfile(member).read()
            if base=='qt_attribution.json':
                # Qt's attribution files permit literal newlines in strings.
                records=json.loads(data,strict=False)
                if isinstance(records,dict):records=[records]
                if not isinstance(records,list) or any(not isinstance(r,dict) for r in records):
                    raise RuntimeError(f'Invalid Qt attribution records: {rel}')
                metadata_count+=1
                for record in records:
                    if 'LicenseFile' not in record:continue
                    reference=record['LicenseFile']
                    if not isinstance(reference,str) or not reference or '\\' in reference or Path(reference).is_absolute():
                        raise RuntimeError(f'Unsafe Qt license reference in {rel}: {reference!r}')
                    resolved=posixpath.normpath(posixpath.join(str(rel.parent),reference))
                    if resolved in {'.','..'} or resolved.startswith('../'):
                        raise RuntimeError(f'Qt license reference leaves archive root: {rel}: {reference!r}')
                    references.append(resolved)
            write_notice(rel,data)
    missing=set(references)-available
    if missing:raise RuntimeError(f'Qt attribution license files missing from source archive: {sorted(missing)}')
    needed=set(references)-extracted
    if needed:
        with tarfile.open(archive) as source:
            for member in source:
                rel=relative_member(member)
                if member.isfile() and str(rel) in needed:
                    write_notice(rel,source.extractfile(member).read())
    if set(references)-extracted:
        raise RuntimeError('Qt attribution license extraction was incomplete')
    return {'metadata_files':metadata_count,'reference_entries':len(references),
            'referenced_files':len(set(references)),'extracted_files':len(extracted)}


def collect_sources_and_notices(folder):
    notices=folder/'licenses'
    shutil.copytree(ROOT/'licenses',notices,dirs_exist_ok=True)
    corresponding=folder/'corresponding-source'
    shutil.copytree(ROOT/'vendor/sources',corresponding,dirs_exist_ok=True)
    for name,archive in [('qtbase','qtbase-everywhere-src-6.8.3.tar.xz'),('pyside','pyside-setup-everywhere-src-6.8.3.tar.xz')]:
        collect_archive_notices(ROOT/'vendor/sources'/archive,notices/name)
    pyinstaller=metadata.distribution('pyinstaller')
    for entry in pyinstaller.files:
        if 'licenses/' in str(entry):
            target=notices/'pyinstaller'/Path(entry).name
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(pyinstaller.locate_file(entry),target)
    apache=Path(metadata.distribution('packaging').locate_file('packaging-'+metadata.version('packaging')+'.dist-info/licenses/LICENSE.APACHE'))
    if apache.exists():shutil.copy2(apache,notices/'Apache-2.0.txt')
    font=Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')
    if font.exists():
        target=folder/'_internal/fonts/DejaVuSans.ttf'
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(font,target)
        (target.parent/'fonts.conf').write_text('<?xml version="1.0"?>\n<fontconfig>\n  <dir prefix="relative">.</dir>\n  <cachedir prefix="xdg">fontconfig</cachedir>\n</fontconfig>\n')
        shutil.copy2('/usr/share/doc/fonts-dejavu-core/copyright',notices/'DejaVu-font-copyright')
    # Build tools needed to regenerate binaries are not runtime requirements.
    for package in ['python3.12','libpython3.12-stdlib','libpython3.12t64']:
        p=Path('/usr/share/doc')/package/'copyright'
        if p.exists():shutil.copy2(p,notices/f'{package}-copyright')


def collect_components(folder, origins):
    internal=folder/'_internal'
    components=[]
    ubuntu_sources=json.loads((ROOT/'licenses/ubuntu-source-provenance.json').read_text())['sources']
    retained_sources={(x['source'],x['version']) for x in ubuntu_sources if 'error' not in x}
    retained_xcb=verify_xcb_payloads()
    for binary in sorted(folder.rglob('*')):
        if binary.is_symlink() or not elf(binary):continue
        rel=str(binary.relative_to(internal)) if internal in binary.parents else binary.name
        origin=origins.get(rel)
        if origin is None and binary.name=='MagicEncoder':
            info={'kind':'application and PyInstaller bootloader','license':'GPL-3.0-or-later; bootloader exception','notice':'NOTICE.md'}
        elif origin is None:
            raise RuntimeError(f'No provenance for binary {binary}')
        elif '/PySide6/' in str(origin) or '/shiboken6/' in str(origin):
            info={'kind':'Qt/PySide/Shiboken community runtime','version':'6.8.3','license':'LGPL-3.0-only option','notice':'licenses/qtbase/ and licenses/pyside/','source_archive':'corresponding-source/qtbase-everywhere-src-6.8.3.tar.xz and pyside-setup-everywhere-src-6.8.3.tar.xz'}
            if binary.name.startswith('libicu'):
                info={'kind':'ICU runtime','version':'73.2','license':'ICU/Unicode permissive','notice':'licenses/icu-73.2-LICENSE'}
        elif origin.name == 'magic-encoder-owned-tool' and ROOT/'vendor/bin' in origin.parents:
            info={'kind':'original application owned-process launcher','license':'GPL-3.0-or-later',
                  'notice':'LICENSE','source_file':'source/scripts/owned_tool_launcher.c',
                  'build_recipe':'source/scripts/build_owned_tool.py'}
        elif origin.name in ['ffmpeg','ffprobe'] and ROOT/'vendor/bin' in origin.parents:
            info={'kind':'FFmpeg/x264 local media tool','version':'8.0.1; x264 b35605ace3ddf7c1a5d67a2eb553f034aef41d55','license':'GPL-3.0-or-later','notice':'licenses/media-tools/','source_archive':'corresponding-source/ffmpeg-8.0.1.tar.xz and x264-b35605ace3ddf7c1a5d67a2eb553f034aef41d55.tar.bz2'}
        else:
            info=package_owner(origin)
            if info is None and ROOT/'vendor/runtime-libs' in origin.parents:
                # Match bytes and copy the notice directly from the retained .deb,
                # never from an old disposable extraction workspace.
                retained=retained_xcb.get(origin.name)
                if retained is None or retained['sha256']!=digest(binary):
                    raise RuntimeError(f'Unowned runtime library {origin}')
                info=dict(retained['component'])
                notice=folder/'licenses/ubuntu'/info['package']/'copyright'
                notice.parent.mkdir(parents=True,exist_ok=True)
                notice.write_bytes(retained['copyright'])
                info['notice']=str(notice.relative_to(folder))
            elif info is not None:
                package=info['package']
                notice=folder/'licenses/ubuntu'/package/'copyright'
                notice.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(Path('/usr/share/doc')/package/'copyright',notice)
                info['notice']=str(notice.relative_to(folder))
                # Components requiring corresponding source are a known finite set.
                if info['source_package'] in {'glib2.0','libgcrypt20','libgpg-error','xz-utils','systemd','dbus','readline','gcc-14'}:
                    if (info['source_package'],info['source_version']) not in retained_sources:
                        raise RuntimeError(f'Missing exact copyleft runtime corresponding source {info}')
                    info['source_archive']='corresponding-source/ubuntu/'
            else:raise RuntimeError(f'Unknown binary origin: {origin}')
        components.append({'path':str(binary.relative_to(folder)),'sha256':digest(binary),'bytes':binary.stat().st_size,'origin':str(origin) if origin else None,**info})
    return components


def dependency_inputs():
    """Pin installed build dependencies and actual interpreter/stdlib bytes."""
    pins={}
    for filename in ('requirements.txt','requirements-dev.txt'):
        for line in (ROOT/filename).read_text().splitlines():
            line=line.strip()
            if not line or line.startswith(('#','-r ')):continue
            name,version=line.split('==',1)
            actual=metadata.version(name)
            if actual!=version:raise RuntimeError(f'Build dependency {name}: expected {version}, found {actual}')
            pins[name]=version
    paths={Path(sys.executable).resolve()}
    for name in pins:
        distribution=metadata.distribution(name)
        for entry in distribution.files or []:
            path=Path(distribution.locate_file(entry))
            if path.is_file() and '__pycache__' not in path.parts and path.suffix!='.pyc':paths.add(path.resolve())
    stdlib=Path(sysconfig.get_path('stdlib'))
    for path in stdlib.rglob('*'):
        if path.is_file() and '__pycache__' not in path.parts and path.suffix!='.pyc':paths.add(path.resolve())
    for path in [Path(sysconfig.get_config_var('LIBDIR'))/sysconfig.get_config_var('LDLIBRARY'),
                 Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
                 Path('/usr/share/doc/fonts-dejavu-core/copyright')]:
        if path.is_file():paths.add(path.resolve())
    return {'pins':pins,'files':[path_identity(path,mtime=False) for path in sorted(paths)]}


def runtime_inputs():
    names=['vendor/bin/ffmpeg','vendor/bin/ffprobe','vendor/bin/magic-encoder-owned-tool',
           'vendor/bin/magic-encoder-owned-tool.build.json']
    paths=[ROOT/name for name in names]
    paths.extend(path for path in (ROOT/'vendor/runtime-libs').iterdir() if path.is_file())
    records=[path_identity(path,relative_to=ROOT,mtime=False) for path in sorted(paths)]
    media=json.loads((ROOT/'evidence/media-build/receipt.json').read_text())
    outputs={item['file']:item for item in media['outputs']}
    for name in ('ffmpeg','ffprobe'):
        relative='vendor/bin/'+name
        expected=outputs.get(relative,{})
        path=ROOT/relative
        if expected.get('sha256')!=digest(path) or expected.get('bytes')!=path.stat().st_size:
            raise RuntimeError(f'Media executable differs from its verified GPL build receipt: {name}')
    helper=json.loads((ROOT/'vendor/bin/magic-encoder-owned-tool.build.json').read_text())
    checks={'output_sha256':ROOT/'vendor/bin/magic-encoder-owned-tool',
            'source_sha256':ROOT/'scripts/owned_tool_launcher.c',
            'build_recipe_sha256':ROOT/'scripts/build_owned_tool.py'}
    if helper.get('status')!='passed' or helper.get('compiler_exit_code')!=0:
        raise RuntimeError('The owned-tool helper lacks a successful compiler receipt')
    for field,path in checks.items():
        if helper.get(field)!=digest(path):raise RuntimeError(f'Owned-tool helper identity mismatch: {field}')
    if not os.access(ROOT/'vendor/bin/magic-encoder-owned-tool',os.X_OK):
        raise RuntimeError('The owned-tool helper must remain executable')
    if digest(Path(helper['compiler']))!=helper['compiler_sha256']:
        raise RuntimeError('Owned-tool helper compiler no longer matches its retained receipt')
    verify_xcb_payloads()
    return records


def verify_xcb_payloads():
    """Match all copied XCB bytes to the exact retained Ubuntu packages."""
    packages=json.loads((ROOT/'licenses/offline-deb-provenance.json').read_text())['packages']
    payloads={}
    for item in packages:
        package=ROOT/'vendor/debs'/item['file']
        if digest(package)!=item['sha256'] or package.stat().st_size!=item['bytes']:
            raise RuntimeError(f'Ubuntu runtime package differs from provenance: {package.name}')
        result=subprocess.run(['dpkg-deb','--fsys-tarfile',str(package)],capture_output=True,check=True)
        with tarfile.open(fileobj=io.BytesIO(result.stdout),mode='r:') as archive:
            members={member.name.removeprefix('./'):member for member in archive}
            copyright_member=members.get(f"usr/share/doc/{item['package']}/copyright")
            if copyright_member is None or not copyright_member.isfile():
                raise RuntimeError(f'Ubuntu runtime package lacks its notice: {package.name}')
            copyright_bytes=archive.extractfile(copyright_member).read()
            control=dict(line.split(': ',1) for line in item['control_fields'].splitlines() if ': ' in line)
            component={'package':item['package'],'version':item['version'],'kind':'Ubuntu XCB runtime',
                       'source_package':control.get('Source',item['package']).split(' (',1)[0],
                       'license':'See retained Ubuntu copyright notice',
                       'deb_file':'source/vendor/debs/'+item['file'],'deb_sha256':item['sha256']}
            for name,member in members.items():
                if '.so.' not in Path(name).name:continue
                target=member
                seen=set()
                while target.issym():
                    if target.name in seen:raise RuntimeError('Runtime package contains a cyclic library link')
                    seen.add(target.name)
                    resolved=os.path.normpath(str(Path(target.name).parent/target.linkname)).removeprefix('./')
                    target=members[resolved]
                if not target.isfile():continue
                sha=hashlib.sha256(archive.extractfile(target).read()).hexdigest()
                key=Path(name).name
                candidate={'sha256':sha,'component':component,'copyright':copyright_bytes}
                if key in payloads and payloads[key]!=candidate:
                    raise RuntimeError(f'Ambiguous retained runtime library: {key}')
                payloads[key]=candidate
    for path in (ROOT/'vendor/runtime-libs').iterdir():
        if not path.is_file() or digest(path)!=payloads.get(path.name,{}).get('sha256'):
            raise RuntimeError(f'Copied runtime library does not match retained package bytes: {path.name}')
    return payloads


def curated_evidence(selection):
    """Snapshot explicit historical files plus every relative Markdown target."""
    paths=set()
    helper=json.loads((ROOT/'vendor/bin/magic-encoder-owned-tool.build.json').read_text())
    paths.add(Path(helper['receipt']))
    if selection is not None:
        if selection.is_relative_to(ROOT) and selection.relative_to(ROOT).parts[0]=='evidence':
            paths.add(selection)
        values=json.loads(selection.read_text())
        for item in values:
            relative=item['path'] if isinstance(item,dict) else item
            path=Path(relative)
            if path.is_absolute() or '..' in path.parts or not path.parts or path.parts[0]!='evidence':
                raise RuntimeError(f'Unsafe curated evidence path: {relative}')
            paths.add(ROOT/path)
    documents=[ROOT/'README.md',*(ROOT/'docs').rglob('*.md')]
    for document in documents:
        for match in re.finditer(r'!?\[[^\]]*\]\(([^)]+)\)',document.read_text()):
            target=match.group(1).split('#',1)[0].strip()
            if target.startswith('<') and '>' in target:target=target[1:target.index('>')]
            if not target or re.match(r'[a-zA-Z][a-zA-Z0-9+.-]*:',target):continue
            path=(document.parent/target).resolve()
            if ROOT not in path.parents:raise RuntimeError(f'Nonportable local Markdown target in {document}: {target}')
            if not path.exists():raise RuntimeError(f'Missing Markdown target in {document}: {target}')
            if path.relative_to(ROOT).parts[0]=='evidence':
                if not path.is_file():raise RuntimeError(f'Link a specific evidence file rather than a whole directory: {target}')
                paths.add(path)
    records=[]
    for path in sorted(paths):
        if path.is_symlink() or not path.is_file():raise RuntimeError(f'Curated evidence is not a regular file: {path}')
        records.append(path_identity(path,relative_to=ROOT,mtime=False))
    return records


def verify_source_archives():
    records=[]
    upstream=json.loads((ROOT/'licenses/source-provenance.json').read_text())['archives']
    distro=json.loads((ROOT/'licenses/ubuntu-source-provenance.json').read_text())['sources']
    for item in upstream:
        source=ROOT/'vendor/sources'/item['file']
        if digest(source)!=item['sha256'] or source.stat().st_size!=item['bytes']:
            raise RuntimeError(f'Source checksum mismatch: {source}')
        records.append(path_identity(source,relative_to=ROOT/'vendor/sources',mtime=False))
    for package in distro:
        if 'error' in package:raise RuntimeError(f'Incomplete source package: {package}')
        for item in [package['dsc'],*package['files']]:
            source=ROOT/'vendor/sources/ubuntu'/item['file']
            if digest(source)!=item['sha256']:raise RuntimeError(f'Ubuntu source checksum mismatch: {source}')
            records.append(path_identity(source,relative_to=ROOT/'vendor/sources',mtime=False))
    return records


def copy_runtime_closure(folder, origins):
    internal=folder/'_internal'
    environment=dict(os.environ,LD_LIBRARY_PATH=':'.join([str(internal),str(internal/'PySide6/Qt/lib'),str(ROOT/'vendor/runtime-libs')]))
    copies=[]
    while True:
        copied=False
        for binary in list(folder.rglob('*')):
            if binary.is_symlink() or not elf(binary):continue
            result=command(['ldd',str(binary)],capture_output=True,env=environment)
            if 'not found' in result.stdout:raise RuntimeError(f'Missing dependency: {binary}\n{result.stdout}')
            for line in result.stdout.splitlines():
                match=re.match(r'\s*(\S+)\s+=>\s+(/\S+)',line)
                if not match:continue
                name,source=match.groups();path=Path(source)
                if name in PLATFORM_LIBS or folder in path.parents:continue
                target=internal/name
                if not target.exists():
                    before=path_identity(path.resolve(),mtime=False)
                    shutil.copy2(path.resolve(),target)
                    if digest(target)!=before['sha256'] or path_identity(path.resolve(),mtime=False)!=before:
                        raise RuntimeError(f'Dependency changed while copying: {path}')
                    origins[name]=path
                    copies.append({'destination':str(target.relative_to(folder)),'origin':before})
                    copied=True
        if not copied:return copies


def check_component_paths(folder, components):
    actual={str(path.relative_to(folder)) for path in folder.rglob('*') if not path.is_symlink() and elf(path)}
    listed={item['path'] for item in components}
    if actual!=listed or len(listed)!=len(components):raise RuntimeError('Actual ELF files do not match the component inventory')
    allowed_qt={'libQt6Core.so.6','libQt6Gui.so.6','libQt6Widgets.so.6','libQt6DBus.so.6','libQt6XcbQpa.so.6'}
    allowed_plugins={'platforms/libqxcb.so','platforms/libqoffscreen.so','platforms/libqminimal.so',
                     'platforminputcontexts/libcomposeplatforminputcontextplugin.so'}
    for item in components:
        path=folder/item['path']
        if path.name.startswith('libQt6') and path.name not in allowed_qt:raise RuntimeError(f'Unapproved Qt module: {path}')
        if 'PySide6/Qt/plugins/' in item['path'] and item['path'].split('PySide6/Qt/plugins/',1)[1] not in allowed_plugins:
            raise RuntimeError(f'Unapproved Qt plugin: {path}')
        for field in ('notice','source_archive','source_file','build_recipe'):
            if field not in item:continue
            prior_parent=None
            for value in item[field].split(' and '):
                target=folder/value
                if not target.exists() and prior_parent is not None:target=prior_parent/value
                if not target.exists():raise RuntimeError(f'Missing component {field}: {item["path"]}: {value}')
                prior_parent=target.parent
    for path in folder.rglob('*'):
        if path.is_symlink():
            resolved=path.resolve(strict=True)
            if folder.resolve() not in resolved.parents:raise RuntimeError(f'Package symlink leaves its folder: {path}')
    return {'elf_files':len(actual),'all_components_accounted_for':True,'qt_plugins_and_modules_allowlisted':True,'symlinks_internal':True}


def audit_archive(archive, folder, required_sources):
    members=validate_archive(archive,expected_root=folder.name)
    expected=tree_identity(folder,mtime=False)
    by_path={item['path']:item for item in expected}
    checked=[]
    with tarfile.open(archive) as stream:
        for member in stream:
            relative=Path(member.name).relative_to(folder.name).as_posix()
            wanted=by_path.pop(relative,None)
            if wanted is None:raise RuntimeError(f'Unlisted archive member: {relative}')
            kind='file' if member.isfile() else 'directory' if member.isdir() else 'symlink'
            if kind!=wanted['type'] or member.mode!=wanted['mode']:raise RuntimeError(f'Archive type/mode mismatch: {relative}')
            if member.issym() and member.linkname!=wanted['target']:raise RuntimeError(f'Archive symlink mismatch: {relative}')
            if member.isfile():
                result=hashlib.sha256()
                content=stream.extractfile(member)
                for block in iter(lambda:content.read(1024*1024),b''):result.update(block)
                if result.hexdigest()!=wanted['sha256'] or member.size!=wanted['bytes']:
                    raise RuntimeError(f'Archive bytes do not match the assembled package: {relative}')
                checked.append({'path':relative,'sha256':result.hexdigest(),'bytes':member.size})
    if by_path:raise RuntimeError(f'Archive omits package members: {sorted(by_path)}')
    actual={item['path']:item for item in checked}
    for item in required_sources:
        name='corresponding-source/'+item['path']
        if actual.get(name,{}).get('sha256')!=item['sha256']:raise RuntimeError(f'Archive lacks exact corresponding source: {name}')
    for name in ('LICENSE','NOTICE.md','licenses/pyinstaller/COPYING.txt'):
        if name not in actual:raise RuntimeError(f'Archive omits a mandatory notice: {name}')
    if 'Magic Encoder is based in part on the work of the FreeType Team.' not in (folder/'NOTICE.md').read_text():
        raise RuntimeError('The actual package lacks its required FreeType acknowledgement')
    exception=(folder/'licenses/pyinstaller/COPYING.txt').read_text()
    if 'special exception' not in exception or 'bootloader' not in exception:
        raise RuntimeError('The actual package lacks the PyInstaller bootloader exception')
    return {'members':len(members),'regular_files_checked':len(checked),'required_source_files':len(required_sources),
            'all_package_bytes_modes_and_symlinks_match':True,'files':checked}


def build(work, output, evidence, *, evidence_list=None):
    if platform.machine()!='aarch64':raise RuntimeError('This binary target is Ubuntu24.04 ARM64. Other targets are unverified.')
    work,output,evidence=reserve_roots([work,output,evidence])
    run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+str(os.getpid())+'-'+uuid.uuid4().hex[:8]
    receipt={'schema_version':2,'run_id':run_id,'started_utc':utc(),'version':VERSION,'target':'Ubuntu24.04 aarch64',
             'complete':False,'status':'building','work_directory':str(work),'output_directory':str(output),
             'evidence_directory':str(evidence),'build_script_sha256':digest(Path(__file__))}
    ownership={'run_id':run_id,'creator_pid':os.getpid(),'started_utc':receipt['started_utc'],'build_script_sha256':receipt['build_script_sha256']}
    for root in (work,output,evidence):(root/'ownership.json').write_text(json.dumps(ownership,indent=2)+'\n')
    try:
        receipt['source_inputs']=source_inputs(ROOT)
        receipt['source_kit_identity']=identity_digest(receipt['source_inputs'])
        receipt['runtime_inputs']=runtime_inputs()
        dependencies=dependency_inputs()
        required_sources=verify_source_archives()
        curated=curated_evidence(evidence_list)
        snapshot=work/'curated-evidence-snapshot';snapshot.mkdir()
        snapshots=[]
        for item in curated:
            target=snapshot/item['path'];target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(ROOT/item['path'],target)
            # These are build-time evidence snapshots. The live clock/log may
            # legitimately advance while the frozen runtime is being built.
            if target.suffix=='.json':json.loads(target.read_text())
            elif target.suffix in ('.jsonl','.ndjson'):
                for line in target.read_text().splitlines():
                    if line.strip():json.loads(line)
            snapshots.append(path_identity(target,relative_to=snapshot,mtime=False))
        curated=snapshots
        receipt['curated_evidence_identity']={'scope':'Build-time snapshots; later acceptance and final clock are external.',
                                             'captured_utc':utc(),'files':curated,'sha256':identity_digest(curated)}
        receipt['freeze_input_identity']={'pins':dependencies['pins'],'dependencies_sha256':identity_digest(dependencies['files']),
                                           'source_kit_sha256':receipt['source_kit_identity'],
                                           'runtime_sha256':identity_digest(receipt['runtime_inputs'])}
        (evidence/'dependency-inputs.json').write_text(json.dumps(dependencies,indent=2)+'\n')
        (evidence/'build-in-progress.json').write_text(json.dumps(receipt,indent=2)+'\n')
        python=ROOT/'.venv/bin/python'
        env=dict(os.environ,PYINSTALLER_CONFIG_DIR=str(work/'pyinstaller-config'),
                 MAGIC_ENCODER_PACKAGE_EVIDENCE=str(evidence),LD_LIBRARY_PATH=str(ROOT/'vendor/runtime-libs'))
        args=[str(python),'-m','PyInstaller','--distpath',str(work/'frozen-dist'),
              '--workpath',str(work/'pyinstaller'),str(ROOT/'scripts/magic_encoder.spec')]
        receipt['freeze_command']=args
        with (evidence/'pyinstaller.log').open('x') as log:
            command(args,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
        if source_inputs(ROOT)!=receipt['source_inputs'] or runtime_inputs()!=receipt['runtime_inputs']:
            raise RuntimeError('Source or runtime inputs changed during full freeze; retain this run and use new directories')
        after_dependencies=dependency_inputs()
        if after_dependencies!=dependencies:raise RuntimeError('Interpreter or build dependencies changed during full freeze')
        analysis=json.loads((evidence/'freeze-inputs.json').read_text())
        analysis_after=json.loads((evidence/'freeze-inputs-final.json').read_text())
        if analysis['origins']!=analysis_after['origins']:raise RuntimeError('Actual freeze origins changed during collection')
        receipt['freeze_input_identity'].update(analysis_origins_sha256=identity_digest(analysis['origins']),
                                                all_before_after_inputs_unchanged=True)
        frozen=work/'frozen-dist/MagicEncoder'
        frozen_tree=tree_identity(frozen,mtime=False)
        receipt['frozen_output_identity']={'sha256':identity_digest(frozen_tree),'files':frozen_tree,'root':str(frozen)}
        (evidence/'frozen-output.json').write_text(json.dumps(receipt['frozen_output_identity'],indent=2)+'\n')
        folder=work/'portable-stage'/f'magic-encoder-{VERSION}-linux-aarch64'
        folder.parent.mkdir()
        if tree_identity(frozen,mtime=False)!=frozen_tree:raise RuntimeError('Frozen output changed before package assembly')
        shutil.copytree(frozen,folder,symlinks=True)
        origins={str(item[0]):Path(item[1]) for item in analysis['binaries'] if len(item)>2 and item[2]!='SYMLINK'}
        receipt['dependency_copies']=copy_runtime_closure(folder,origins)
        collect_sources_and_notices(folder)
        components=collect_components(folder,origins)
        generated=json.dumps(components,indent=2)+'\n'
        (folder/'licenses/bundle-components.json').write_text(generated)
        (evidence/'bundle-components.json').write_text(generated)
        source=folder/'source';source.mkdir()
        for item in receipt['source_inputs']:
            target=source/item['path'];target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(ROOT/item['path'],target)
        (source/'licenses/bundle-components.json').write_text(generated)
        for item in curated:
            target=source/item['path'];target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(snapshot/item['path'],target)
            if digest(target)!=item['sha256']:raise RuntimeError(f'Curated evidence changed while copying: {item["path"]}')
        if source_inputs(source)!=receipt['source_inputs'] or source_inputs(ROOT)!=receipt['source_inputs']:
            raise RuntimeError('Static source-kit inputs changed or were copied incompletely')
        shutil.copytree(ROOT/'fixtures',folder/'fixtures',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        for name in ('LICENSE','NOTICE.md'):shutil.copy2(ROOT/name,folder/name)
        install=(ROOT/'docs/INSTALL.md').read_text()
        (folder/'INSTALL.md').write_text(install.replace('](local-presets.md)','](source/docs/local-presets.md)'))
        shutil.copytree(ROOT/'evidence/media-build',folder/'evidence/media-build')
        receipt['component_audit']=check_component_paths(folder,components)
        receipt['components']=len(components)
        receipt['package_directory']=str(output/folder.name)
        receipt['freeze_complete_utc']=utc()
        packaged={**receipt,'scope':'Build-time source/runtime snapshot. Final archive SHA and runtime acceptance are external.',
                  'archive_identity_external':True}
        (folder/'evidence/packaging').mkdir(parents=True)
        (folder/'evidence/packaging/build-receipt.json').write_text(json.dumps(packaged,indent=2)+'\n')
        (folder/'SYMLINKS.json').write_text(json.dumps([item for item in tree_identity(folder,mtime=False) if item['type']=='symlink'],indent=2)+'\n')
        file_hashes=[f'{digest(path)}  {path.relative_to(folder)}' for path in sorted(folder.rglob('*')) if path.is_file() and not path.is_symlink()]
        (folder/'SHA256SUMS').write_text('\n'.join(file_hashes)+'\n')
        final_folder=output/folder.name
        # The work root may be on a separate tmpfs. Create a new durable tree
        # and compare every byte, mode and symlink before publishing an archive.
        assembled=tree_identity(folder,mtime=False)
        shutil.copytree(folder,final_folder,symlinks=True)
        if tree_identity(final_folder,mtime=False)!=assembled:
            raise RuntimeError('Cross-filesystem package copy failed full identity validation')
        receipt['durable_copy_identity']={'sha256':identity_digest(assembled),'all_bytes_modes_and_symlinks_match':True,
                                          'staging_directory':str(folder),'staging_preserved':True}
        archive=output/(folder.name+'.tar.gz')
        temporary=output/('.archive-stage-'+uuid.uuid4().hex)
        with temporary.open('xb') as stream:
            with tarfile.open(fileobj=stream,mode='w:gz',compresslevel=6) as tar:tar.add(final_folder,arcname=folder.name,recursive=True)
            stream.flush();os.fsync(stream.fileno())
        receipt['archive_audit']=audit_archive(temporary,final_folder,required_sources)
        if source_inputs(ROOT)!=receipt['source_inputs'] or runtime_inputs()!=receipt['runtime_inputs']:
            raise RuntimeError('Source/runtime inputs changed before final archive publication')
        os.link(temporary,archive,follow_symlinks=False)
        receipt['retained_stage_archive']=str(temporary)
        descriptor=os.open(output,os.O_RDONLY|getattr(os,'O_DIRECTORY',0))
        try:os.fsync(descriptor)
        finally:os.close(descriptor)
        receipt['archive']={'path':str(archive),'bytes':archive.stat().st_size,'sha256':digest(archive)}
        receipt.update(complete=True,status='passed',finished_utc=utc())
        print(json.dumps(receipt['archive'],indent=2))
        return receipt
    except BaseException as exc:
        receipt.update(status='failed',error=f'{type(exc).__name__}: {exc}',finished_utc=utc())
        raise
    finally:
        (evidence/'build-receipt.json').write_text(json.dumps(receipt,indent=2)+'\n')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+str(os.getpid())+'-'+uuid.uuid4().hex[:8]
    parser.add_argument('--work-dir',type=Path,default=ROOT/'.build'/('portable-'+stamp))
    parser.add_argument('--output',type=Path,default=ROOT/'dist'/('portable-'+stamp))
    parser.add_argument('--evidence-dir',type=Path,default=ROOT/'evidence/packaging'/('portable-'+stamp))
    parser.add_argument('--evidence-list',type=Path,default=ROOT/'evidence/phase3-preparation/deliverable-link-audit/curated-evidence-copy-list.json',help='Explicit local evidence selection; recorded as build-time snapshots')
    args=parser.parse_args(argv)
    try:
        build(args.work_dir,args.output,args.evidence_dir,evidence_list=args.evidence_list)
        return 0
    except (OSError,RuntimeError,ValueError,subprocess.CalledProcessError) as exc:
        print(json.dumps({'complete':False,'error':f'{type(exc).__name__}: {exc}'}),file=sys.stderr)
        return 2


if __name__=='__main__':raise SystemExit(main())
