"""Reject incomplete, altered or unsafe local distribution artifacts."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tarfile

import pytest

from scripts import build_portable
from scripts.package_identity import (identity_digest, path_identity, reserve_roots,
                                      tree_identity, validate_archive)
from scripts.test_offline_install import container_prefix, check_zip, run_check, IMAGE

pytestmark = pytest.mark.skipif(int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3")) < 3,
                                reason="Final local packaging, hours 8–12")


def test_new_roots_preserve_existing_paths_and_reject_overlap_or_links(tmp_path):
    occupied=tmp_path/'prior'
    occupied.mkdir();(occupied/'original').write_bytes(b'prior final artifact')
    before=tree_identity(occupied)
    fresh=tmp_path/'must not be created'
    with pytest.raises(RuntimeError,match='already exists'):reserve_roots([fresh,occupied])
    assert not fresh.exists() and tree_identity(occupied)==before
    with pytest.raises(RuntimeError,match='overlap'):reserve_roots([fresh,fresh/'nested'])
    assert not fresh.exists()
    link=tmp_path/'alias';link.symlink_to(occupied,target_is_directory=True)
    with pytest.raises(RuntimeError,match='symbolic link'):reserve_roots([link/'child'])
    assert tree_identity(occupied)==before
    roots=reserve_roots([tmp_path/'new work',tmp_path/'new output',tmp_path/'new evidence'])
    assert len(roots)==3 and all(path.is_dir() for path in roots)


@pytest.mark.parametrize('mutation',['bytes','extra','mode','mtime','symlink'])
def test_complete_tree_identity_detects_each_artifact_change(tmp_path,mutation):
    path=tmp_path/'payload';path.write_bytes(b'actual retained bytes')
    link=tmp_path/'alias';link.symlink_to('payload')
    before=tree_identity(tmp_path)
    if mutation=='bytes':path.write_bytes(b'altered retained bytes')
    elif mutation=='extra':(tmp_path/'unexpected').write_bytes(b'extra')
    elif mutation=='mode':path.chmod(0o400)
    elif mutation=='mtime':os.utime(path,ns=(path.stat().st_atime_ns,path.stat().st_mtime_ns+1000))
    else:link.unlink();link.symlink_to('different')
    assert tree_identity(tmp_path)!=before
    assert identity_digest(tree_identity(tmp_path))!=identity_digest(before)


@pytest.mark.parametrize('case',['traversal','absolute','escaping_link','link_child','hardlink'])
def test_unsafe_tar_is_rejected_before_extraction(tmp_path,case):
    archive=tmp_path/'unsafe.tar'
    with tarfile.open(archive,'w') as stream:
        if case in ('escaping_link','link_child','hardlink'):
            member=tarfile.TarInfo('package/alias')
            member.type=tarfile.LNKTYPE if case=='hardlink' else tarfile.SYMTYPE
            member.linkname='../../outside' if case=='escaping_link' else 'target'
            stream.addfile(member)
            if case=='link_child':
                child=tarfile.TarInfo('package/alias/child');child.size=1
                stream.addfile(child,io.BytesIO(b'x'))
        else:
            member=tarfile.TarInfo('../outside' if case=='traversal' else '/absolute')
            member.size=1;stream.addfile(member,io.BytesIO(b'x'))
    with pytest.raises(RuntimeError):validate_archive(archive)
    assert not (tmp_path/'outside').exists()


def test_static_sourcekit_includes_c_tests_docs_metadata_and_preserves_generated_boundary(tmp_path):
    paths=['magic_encoder/new_module.py','scripts/owned_tool_launcher.c','scripts/build_owned_tool.py',
           'scripts/magic_encoder.spec','tests/test_regression.py','docs/INSTALL.md','fixtures/spec.json',
           'licenses/source-provenance.json','vendor/debs/example.deb','requirements.txt','pyproject.toml']
    for name in [*paths,'licenses/bundle-components.json']:
        path=tmp_path/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(name.encode())
    before=build_portable.source_inputs(tmp_path)
    assert {item['path'] for item in before}==set(paths)
    (tmp_path/'scripts/owned_tool_launcher.c').write_bytes(b'changed launcher implementation')
    assert build_portable.source_inputs(tmp_path)!=before
    current=build_portable.source_inputs(tmp_path)
    (tmp_path/'licenses/bundle-components.json').write_bytes(b'run-local generated inventory')
    assert build_portable.source_inputs(tmp_path)==current


def test_sourcekit_rejects_links_to_unshipped_external_inputs(tmp_path):
    outside=tmp_path/'outside';outside.write_text('external source')
    source=tmp_path/'scripts';source.mkdir()
    (source/'recipe.py').symlink_to(outside)
    with pytest.raises(RuntimeError,match='regular local'):
        build_portable.source_inputs(tmp_path)


def test_archive_member_limit_is_checked_before_extraction(tmp_path):
    archive=tmp_path/'bounded.tar'
    with tarfile.open(archive,'w') as stream:
        for name in ('package','package/first','package/second'):
            member=tarfile.TarInfo(name)
            member.type=tarfile.DIRTYPE if name=='package' else tarfile.REGTYPE
            stream.addfile(member)
    with pytest.raises(RuntimeError,match='exceeds 2'):
        validate_archive(archive,limit=2)


def test_xcb_notices_and_provenance_come_from_retained_debs_without_old_build_tree(tmp_path,monkeypatch):
    import shutil
    root=build_portable.ROOT
    for name in ('licenses/offline-deb-provenance.json','licenses/ubuntu-source-provenance.json'):
        target=tmp_path/name;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(root/name,target)
    for directory in ('vendor/debs','vendor/runtime-libs'):
        (tmp_path/directory).mkdir(parents=True)
        for path in (root/directory).iterdir():
            if path.is_file():shutil.copy2(path,tmp_path/directory/path.name)
    monkeypatch.setattr(build_portable,'ROOT',tmp_path)
    retained=build_portable.verify_xcb_payloads()
    assert len(retained)==12 and all(item['copyright'] for item in retained.values())
    library=tmp_path/'vendor/runtime-libs/libxcb-cursor.so.0'
    bundle=tmp_path/'new bundle';internal=bundle/'_internal';internal.mkdir(parents=True)
    shutil.copy2(library,internal/library.name)
    components=build_portable.collect_components(bundle,{library.name:library})
    assert len(components)==1 and components[0]['package']=='libxcb-cursor0'
    assert (bundle/components[0]['notice']).read_bytes()==retained[library.name]['copyright']
    assert components[0]['sha256']==path_identity(library)['sha256']
    assert not (tmp_path/'.build').exists()


def test_actual_archive_audit_detects_altered_source_and_requires_complete_notices(tmp_path):
    folder=tmp_path/'package';folder.mkdir()
    (folder/'LICENSE').write_text('GPL-3.0-or-later')
    (folder/'NOTICE.md').write_text('Magic Encoder is based in part on the work of the FreeType Team.')
    notice=folder/'licenses/pyinstaller/COPYING.txt';notice.parent.mkdir(parents=True)
    notice.write_text('special exception for the bootloader')
    source=folder/'corresponding-source/exact-source.tar';source.parent.mkdir()
    source.write_bytes(b'exact retained original archive bytes')
    (folder/'source-link').symlink_to('corresponding-source/exact-source.tar')
    required=[path_identity(source,relative_to=folder/'corresponding-source',mtime=False)]
    archive=tmp_path/'package.tar'
    with tarfile.open(archive,'w') as stream:stream.add(folder,arcname='package')
    assert build_portable.audit_archive(archive,folder,required)['all_package_bytes_modes_and_symlinks_match']
    source.write_bytes(b'unverified replacement archive')
    with pytest.raises(RuntimeError,match='Archive bytes'):build_portable.audit_archive(archive,folder,required)


def test_offline_container_has_fixed_image_no_network_no_root_and_no_reuse(tmp_path):
    argv=container_prefix(IMAGE,1000)
    assert argv[:5]==['docker','run','--rm','--pull','never']
    assert argv[argv.index('--network')+1]=='none'
    assert '--read-only' in argv and '--cap-drop' in argv and '--security-opt' in argv
    assert argv[argv.index('--user')+1].split(':')[0]=='1000'
    for image,uid in [(IMAGE,0),('latest',1000)]:
        with pytest.raises(RuntimeError):container_prefix(image,uid)
    assert 'venv' not in ' '.join(argv)


def test_offline_failure_receipt_is_final_and_never_deletes_prior_archive(tmp_path):
    archive=tmp_path/'bad-package.tar'
    with tarfile.open(archive,'w') as stream:
        member=tarfile.TarInfo('unrecognized-root/file');member.size=1
        stream.addfile(member,io.BytesIO(b'x'))
    prior=archive.with_suffix(archive.suffix+'.previous');prior.write_bytes(b'prior artifact')
    before=path_identity(archive);old=path_identity(prior)
    output=tmp_path/'new validation'
    assert run_check(archive,output,IMAGE,1000)==2
    receipt=json.loads((output/'receipt.json').read_text())
    assert not receipt['complete'] and receipt['status']=='failed' and receipt['finished_utc']
    assert receipt['archive_unchanged'] and receipt['returncode'] is None
    assert receipt['commands']==[] and 'Expected exactly' in receipt['error']
    assert path_identity(archive)==before and path_identity(prior)==old
    retained=path_identity(output/'receipt.json')
    with pytest.raises(RuntimeError,match='already exists'):run_check(archive,output,IMAGE,1000)
    assert path_identity(output/'receipt.json')==retained


def test_independent_zip_check_rejects_crc_valid_content_with_wrong_manifest_hash(tmp_path):
    import hashlib,zipfile
    manifest={'entries':[{'output':'campaign/file.mp4','output_sha256':hashlib.sha256(b'expected').hexdigest(),
                           'caption_sha256':None}]}
    archive=tmp_path/'delivery.zip'
    with zipfile.ZipFile(archive,'x') as stream:
        stream.writestr('manifest.json',json.dumps(manifest))
        stream.writestr('campaign/file.mp4',b'altered content with a valid ZIP CRC')
    with pytest.raises(RuntimeError,match='differs'):check_zip(archive)
