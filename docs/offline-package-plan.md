# Offline distribution plan

Initial plan captured before the build clock on 2026-12-02. Provisional 0.1.0 verification now exists: `evidence/packaging/build-receipt.json` records source/artifact hashes; `evidence/offline-install/provisional-phase1/receipt.json` records a successful fresh, non-root, network-disabled Ubuntu 24.04 ARM64 extraction, Qt startup, twelve-output export, postflight and ZIP. This remains a provisional build for the twelve-hour task; final phase 2/3 code requires a fresh package and offline check.

## Target and install contract

Deliver a no-root portable tar archive for Ubuntu 24.04 ARM64, the available verified host. Extract and run `./MagicEncoder`; no package manager, account, network service, telemetry or paid component is required. Other operating systems receive source and build instructions, without a tested binary-support claim. First clean-room test uses `docker run --rm --network none` with a fresh Ubuntu 24.04 ARM64 filesystem, the extracted archive and task-only evidence mounts. The host graphical display remains outside this container proof; Qt offscreen launch and CLI real inspection/export establish the isolated runtime, followed by a native desktop check.

Use PyInstaller one-folder mode, rather than a self-extracting hidden bundle. Preserve visible, replaceable Qt shared objects, include application source and build instructions, and do not impose license terms that restrict modified-library debugging. Prefer the Qt widgets and offscreen/xcb platform plugins actually used by the app. Inventory every shipped object and its dependency resolution before delivery.

## Media tools and source rights

Do not redistribute the installed Ubuntu FFmpeg build: it enables many external codecs and would require reconciling a substantially larger corresponding-source set. Instead compile FFmpeg 8.0.1 with x264 stable commit `b35605ace3ddf7c1a5d67a2eb553f034aef41d55`, static FFmpeg libraries, GPL/version3 enabled, autodetection/network/device input disabled, and no third-party codec beyond x264. Keep built-in codecs and filters to cover the bounded campaign fixtures. Native FFmpeg AAC encoding has no required paid implementation. A shared glibc runtime remains an Ubuntu platform requirement.

Ship the exact FFmpeg and x264 source archives, archive SHA-256, full configure command, compiler/build receipts, all applicable upstream licenses, and the build script beside the binaries. Retain upstream source without modifications unless a later receipt explicitly records a patch. The application is GPL-3.0-or-later; the bundled media binaries are built with GPLv3-or-later compatibility. Verify `ffmpeg -L`, `-buildconf`, encoders, protocols and dynamic dependencies after building. No `--enable-nonfree` component is permitted. The final bundled tools further use `--disable-protocols --enable-protocol=file,pipe`; their measured protocol inventory contains exactly file and pipe.

FFmpeg describes its optional GPL components and source/build disclosure at [FFmpeg legal](https://ffmpeg.org/legal.html). VideoLAN provides x264 under GPL and a separate optional commercial license at [x264](https://www.videolan.org/developers/x264.html). No commercial license is acquired. This plan establishes copyright-source distribution compliance for the delivered local build; it does not make a patent-clearance claim.

## Qt and Python rights

PySide6 Essentials and shiboken6 are pinned at 6.8.3, using the public community distribution. Qt for Python documents LGPLv3/GPLv3 licensing at [Qt for Python 6.8](https://doc.qt.io/qtforpython-6.8/), with additional third-party notices in [its license documentation](https://doc.qt.io/qtforpython-6.8/licenses.html). Preserve wheel license files and ship exact official sources for pyside-setup 6.8.3 (including Shiboken) and every Qt module present in the final archive. The provisional archive contains only Qtbase modules and xcb/offscreen/minimal/compose plugins. QML, SVG, Wayland, network and remote-display plugins are excluded. Include third-party notices embedded in those source archives and inventory any external shared library copied by PyInstaller. Include CPython and PyInstaller notices, and document their source versions/build route. PyInstaller’s bootloader license exception permits the generated application’s chosen GPL license.

Official source indexes: [Qt 6.8.3 modules](https://download.qt.io/archive/qt/6.8/6.8.3/submodules/), [PySide 6.8.3 sources](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.8.3-src/).

## Required evidence before calling the package runnable

1. Exact archive hashes and component manifest, including source archives and license texts.
2. Startup and real FFmpeg/ffprobe invocation after extraction with no host virtualenv or absolute build path.
3. Clean offline Ubuntu container GUI-offscreen launch, CLI inspection, real batch export and postflight checks using only the archive and fixtures.
4. Offline filesystem tests preserve originals and reuse validated successes; independent application interruption/resumption proof is owned by the engine lane.
5. Native desktop smoke test with visible UI; installed-display dependencies explicitly listed if different from the container.
6. Task containers use `--rm`; remove only the task-built image after verification. Clean package build caches only once no task process uses them; retain release archives, source archives, fixtures and receipts.
