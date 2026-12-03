# Native UI evidence

The initial implementation uses real PySide6 widgets and local FFmpeg/ffprobe workers. The following evidence is local and unpublished. It is not a rendered mockup.

- `evidence/ui-phase1-native.mp4` is the continuous initial native journey: import the original six-clip folder, review source/proposed rotation, load explicitly reviewed authored fixture choices, approve plans, and export twelve checked outputs. Its JSON receipt lists actual actions and final job states. The recording decodes completely; selected key frames were visually inspected.
- `evidence/frozen-native-xcb/actual-main-window.png` and `receipt.json` establish a real native launch of the provisional frozen ARM64 binary without host `LD_LIBRARY_PATH` or `QT_PLUGIN_PATH`. This binary predates the later layout/security fixes; the final package needs a fresh build/check after phase 3.
- `evidence/ui-1366-before-frames/01-imported-preflight.png` shows the verified initial small-screen defect: a 1392×935 frame exceeded the 1366×768 desktop and hid lower actions.
- `evidence/ui-1366-final2-frames/02-preview-ready.png` shows the corrected actual imported queue with real source/proposed frames. The 1344×745 frame fits the desktop; source import, both preset editors, destination and Start queue are fully visible. Its JSON receipt records bounds and clipping checks.
- `evidence/ui-1366-final2-frames/03-sidebar-lower-actions.png` shows the remaining review/license actions reached using the native sidebar scrollbar. The capture helper records the key action and confirms those buttons are fully visible.

The initial window now fits the available desktop, while preserving the 1060×700 minimum. The sidebar scrolls when needed, and import moves focus into the queue so disabling source controls does not unexpectedly scroll the sidebar. Disabled selected presets keep a visible selected state. `scripts/capture_native_demo.py --screen 1366x768 --inspect-only` reproduces this inspection with a fresh project/output path, without exporting the campaign again. It uses the same application/font startup as the delivered GUI and closes its private display/recorder processes.

`tests/test_native_ui.py` exercises actual widget interactions, worker inspection, plan approval, real export, unchanged-file hashes and queue completion. The latest run after preview input-format restriction and layout changes passed. Engine phase 2/3 checks and final native delivery/preset-reuse recording remain scheduled in their respective phases.
