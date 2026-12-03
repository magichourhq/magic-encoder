# Rebuild and run the regression suite

The original Python application is in `magic_encoder/`. The native GUI and CLI share the same local inspection/export engine. The tested development host is Ubuntu 24.04 ARM64 with Python 3.12, Python venv/pip support, GCC, binutils, GNU make, pkg-config and libc development headers. The application requires Python 3.11 or newer; these build scripts require Python 3.12 or newer. Source tests and fixture generation need a development FFmpeg/ffprobe with the `lavfi` input device, including the system installation on the tested host. The bundled local media tools deliberately omit input devices. The portable end-user app needs none of these development tools.

Run every command below from the repository root. If starting with the extracted portable kit, first enter its `source/` folder, then link the retained archives at the path expected by the build scripts:

```sh
cd magic-encoder-0.1.0-linux-aarch64/source
mkdir -p vendor
ln -s ../../corresponding-source vendor/sources
```

The `ln` command is for an unmodified extracted kit whose `vendor/sources` path does not already exist. A source checkout can instead keep its retained archives directly at `vendor/sources/`.

In a source checkout, create one virtual environment and install the pinned public community packages. A development internet connection can retrieve them; the resulting portable archive installs offline:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
```

Keep the delivered `corresponding-source/` archives at `vendor/sources/` when rebuilding from the portable kit. The exact source URLs and SHA-256 are in the license provenance JSON files. Do not substitute a new upstream archive under an old filename. `scripts/build_media_tools.py` verifies retained FFmpeg/x264 hashes before extracting them, compiles with at most 2 make jobs and records all configure/compiler commands:

```sh
python3 scripts/build_media_tools.py
```

The command never downloads anything and builds only from retained archives. It outputs `vendor/bin/ffmpeg` and `vendor/bin/ffprobe`, both with file/pipe protocols only. It uses the native AAC encoder and GPL-compatible x264. The application source finds these local tools automatically. Inputs and outputs remain local files.

The six small XCB libraries missing from the build host were downloaded as untouched Ubuntu packages at `vendor/debs/` and are recorded in `licenses/offline-deb-provenance.json`. The portable source kit includes these exact small packages. Prepare them without installing system packages:

```sh
mkdir -p .build/deb-runtime vendor/runtime-libs
for package_file in vendor/debs/*.deb; do
  dpkg-deb -x "$package_file" .build/deb-runtime
done
cp -L .build/deb-runtime/usr/lib/aarch64-linux-gnu/libxcb-*.so.* vendor/runtime-libs/
```

Preserve their machine-readable copyright notices. These are source-build prerequisites; the portable archive already contains the needed libraries.

Run the source GUI and regression suite:

```sh
python3 scripts/build_owned_tool.py
LD_LIBRARY_PATH="$PWD/vendor/runtime-libs${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" .venv/bin/python -m magic_encoder
.venv/bin/python -m pytest -q
```

The original GPL launcher is built from `scripts/owned_tool_launcher.c`. It
protects owned FFmpeg/ffprobe and preview processes if their actual parent dies.
Its compiler/source/ELF receipt is retained beside `vendor/bin/` and under
`evidence/owned-tool-build/`. A source Linux run requires this helper; the
portable runtime already includes it and needs no compiler.

The regression tests operate only on original synthetic fixtures and temporary project directories. Fixtures can be regenerated with `python3 scripts/generate_fixtures.py`; this is an intentional write to the fixture folder, so preserve any fixture changes you want before running it.

The application selects usable local tools in this order: explicit constructor paths, the `MAGIC_ENCODER_FFMPEG` and `MAGIC_ENCODER_FFPROBE` environment variables, bundled/sibling `bin/` folders, the source checkout's `vendor/bin/`, then `PATH`. Give both environment variables absolute executable paths to test a particular installed stack. A missing or non-executable override is skipped, so inspect the reported tool versions before treating a run as compatibility evidence. Import accepts self-contained MP4/MOV/M4V and Matroska/WebM video files; it does not import Adobe projects or AME presets.

Freeze and package the current source, then run its offline extraction/export test with an already available Ubuntu 24.04 ARM64 image:

```sh
.venv/bin/python scripts/build_portable.py \
  --work-dir /dev/shm/magic-encoder-build-UNIQUE \
  --output dist/portable-UNIQUE \
  --evidence-dir evidence/packaging/portable-UNIQUE
python3 scripts/test_offline_install.py \
  --archive dist/portable-UNIQUE/magic-encoder-0.1.0-linux-aarch64.tar.gz \
  --image sha256:cd04f18ea6639206fcecf4c148bde909cd08098e1d0569117c2af59242059558 \
  --label local-check
```

Replace `UNIQUE` with one new run name. All three selected roots must be absent
and must not overlap. Defaults also choose unique roots. Failed runs remain for
inspection; choose new roots for a retry. There is no old-tree deletion,
overwrite or skip-freeze option. A tmpfs work root is optional; use another new
local work folder if `/dev/shm` has insufficient memory. Durable output and
evidence stay outside the transient work folder. Cross-filesystem publication
compares every copied byte, mode and symlink before creating the final archive.

The package build records the full static source kit, all eleven installed pins,
actual interpreter/dependency/freeze origins, helper/media/runtime identities,
frozen output tree, component/source/notices audit and final artifact SHA.
Generated component inventories stay inside the new run and package. The working
repository's previous inventory is preserved. Curated evidence is copied
physically below `source/evidence/` as a build-time snapshot.

The offline tester creates an exclusive new workspace and never reuses a prior
receipt or failed project. It asserts Ubuntu 24.04 ARM64 and a non-root UID,
uses the full immutable local image ID with `--pull never`, `--rm`, a read-only
container root, dropped capabilities and `--network none`. No host virtual
environment is mounted. It extracts into relocated paths with spaces/Unicode,
runs from a different directory with a new HOME, and mounts the bundle/originals
read-only. It checks full file/type/mode/symlink/nanosecond-mtime inventories,
all twelve actual exports, fresh folder checks, ZIP member hashes and full
saved-preset reuse in fresh frozen processes. A separate stdlib-only checker
independently decodes the retained canonical delivery with two local tool stacks.
Failures still receive finished receipts and preserved diagnostics. Native XCB,
both preview images, direct PID1 recovery and parent-only orphan handling have
separate exact-archive receipts; the offscreen smoke does not prove them.

Packaging copies selected Ubuntu runtime libraries and enforces their exact source-package versions against `licenses/ubuntu-source-provenance.json`. If the build host has newer or different copyleft runtime libraries, preserve the matching original source archives and distribution patches, verify their hashes, and update that provenance before rebuilding. Do not relabel a newer binary with an older library's source record. This rule concerns redistributed library/source matching; it is not an end-user update or activation requirement.

PySide6/Qt source rebuilding is documented in the retained upstream `pyside-setup` and `qtbase` source archives, including their CMake/configure files, third-party sources and public build scripts. The copied community wheel libraries are unmodified code, with PyInstaller's usual relocation of loader paths. Compatible modified Qt shared objects can replace those in `_internal/PySide6/Qt/lib/`; keep their ABI and platform plugins consistent. The application source and build script are included to rebuild the complete executable if needed. No signature check or account prevents running a modified build.

The delivered binary's clean offline extraction and runtime are tested. A fresh-machine source-kit rebuild, a full modified-Qt rebuild and bit-for-bit reproduction of upstream community wheels are separate checks and are not claimed by those runtime receipts.

An explicit installed-tool compatibility run is reproducible with `.venv/bin/python scripts/test_system_ffmpeg.py --output evidence/local-stack-check`. The output folder must be new. Its receipt records the exact candidate and independent tool versions, all twelve campaign outputs, original hashes/mtimes and checks. The retained `evidence/system-ffmpeg6/receipt.json` passed using Ubuntu 6.1.1 as candidate and bundled 8.0.1 as the independent checker. Passing temporary output media is removed after process checks; failures retain their workspace. This source-development check is separate from the portable offline installation test.
