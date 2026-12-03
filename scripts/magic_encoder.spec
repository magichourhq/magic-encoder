# SPDX-License-Identifier: GPL-3.0-or-later
# Execute via scripts/build_portable.py so paths and dependency receipts are fixed.
from pathlib import Path
import os
import json
import hashlib

root = Path(SPECPATH).parent
runtime = root / 'vendor/runtime-libs'
media = root / 'vendor/bin'
extra = [(str(media/n), 'bin') for n in ('ffmpeg','ffprobe','magic-encoder-owned-tool')]
extra += [(str(p), '.') for p in runtime.glob('*.so.*') if p.name.count('.') <= 3]
a = Analysis(
    [str(root/'scripts/frozen_entry.py')], pathex=[str(root)], binaries=extra,
    datas=[], hiddenimports=['magic_encoder.ui'],
    excludes=['PySide6.QtNetwork','PySide6.QtQml','PySide6.QtQuick','PySide6.QtSvg',
              'PySide6.QtWebEngineCore','PySide6.QtMultimedia','tkinter','pytest'],
    noarchive=False,
)
# The app uses Qt Widgets, local PPM previews and the xcb desktop backend.
# Remove unrelated plugin families and their corresponding Qt modules.
allowed_platforms = {'libqxcb.so','libqoffscreen.so','libqminimal.so'}
allowed_qt = {'libQt6Core.so.6','libQt6Gui.so.6','libQt6Widgets.so.6',
              'libQt6DBus.so.6','libQt6XcbQpa.so.6'}
def retained(item):
    destination = item[0]
    name = Path(destination).name
    if name.startswith('libQt6') and name not in allowed_qt:
        return False
    if 'PySide6/Qt/plugins/' in destination:
        relative = destination.split('PySide6/Qt/plugins/',1)[1]
        if relative.startswith('platforms/'):
            return name in allowed_platforms
        if relative.startswith('platforminputcontexts/'):
            return name == 'libcomposeplatforminputcontextplugin.so'
        return False
    return True
a.binaries = [x for x in a.binaries if retained(x)]
a.datas = [x for x in a.datas if retained(x)]
# Analysis initially follows every optional plugin dependency. Retain only the
# shared-library closure of the modules and platform plugins used above, so a
# removed GTK/Wayland plugin does not leave unrelated copyleft runtimes behind.
import subprocess
import re
by_name = {Path(x[0]).name:x for x in a.binaries if x[2] != 'SYMLINK'}
roots = [x for x in a.binaries if x[2] != 'SYMLINK' and
         (not Path(x[0]).name.startswith('lib') or
          'Qt/plugins/' in x[0] or Path(x[0]).name.startswith('libpython'))]
keep = set()
queue = list(roots)
while queue:
    entry = queue.pop()
    if entry[0] in keep:
        continue
    keep.add(entry[0])
    result = subprocess.run(['readelf','-d',entry[1]],capture_output=True,text=True)
    for name in re.findall(r'NEEDED.*?\[(.*?)\]',result.stdout):
        if name in by_name:
            queue.append(by_name[name])
kept_names = {Path(x).name for x in keep}
a.binaries = [x for x in a.binaries if x[0] in keep or
              (x[2] == 'SYMLINK' and Path(x[1]).name in kept_names)]
configured = os.environ.get('MAGIC_ENCODER_PACKAGE_EVIDENCE')
if not configured or not Path(configured).is_absolute():
    raise RuntimeError('Use build_portable.py with an explicit absolute package evidence directory')
receipt_dir = Path(configured)
if receipt_dir.is_symlink() or not receipt_dir.is_dir():
    raise RuntimeError('The owning builder must reserve its package evidence directory')
def origin_inputs():
    origins = set()
    for group in (a.binaries, a.datas, a.pure, a.scripts):
        for item in group:
            if len(item) < 2 or not item[1] or (len(item) > 2 and item[2] == 'SYMLINK'):
                continue
            path = Path(item[1])
            if path.is_file():
                origins.add(path.resolve())
    records = []
    for path in sorted(origins):
        checksum = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                checksum.update(block)
        info = path.stat()
        records.append({'path':str(path),'sha256':checksum.hexdigest(),'bytes':info.st_size,'mode':info.st_mode & 0o777})
    return records
before_origins = origin_inputs()
(receipt_dir/'freeze-inputs.json').write_text(json.dumps({'binaries':list(a.binaries),'datas':list(a.datas),'origins':before_origins},indent=2)+'\n')
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='MagicEncoder',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
          console=True, disable_windowed_traceback=False)
collection = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False,
                     name='MagicEncoder')
after_origins = origin_inputs()
(receipt_dir/'freeze-inputs-final.json').write_text(json.dumps({'origins':after_origins},indent=2)+'\n')
if before_origins != after_origins:
    raise RuntimeError('Actual Python/data/binary origins changed during frozen collection')
