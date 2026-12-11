# Third-party notices

This file accompanies the **Tascam Notes** application and its binary
distribution (`TascamNotes.exe`, `TascamNotesSetup.exe`).

Tascam Notes is an independent project. It is **not** an official TASCAM
product and is **not** affiliated with, endorsed by, or sponsored by TEAC
Corporation or TASCAM. "TASCAM", "DR-22WL" and "DR-44WL" are trademarks of
TEAC Corporation and are used here only to describe hardware compatibility.

The source code of Tascam Notes itself is licensed under the **MIT** license
(see `LICENSE`).

---

## FFmpeg (important)

The Windows build bundles an **FFmpeg** executable supplied by the
`imageio-ffmpeg` package:

| Item | Value |
|---|---|
| Binary | `ffmpeg-win-x86_64-v9.0.2.exe` |
| Version | FFmpeg 9.0.2 |
| Build | gyan.dev, configured with `--enable-gpl --enable-version3` |
| License | **GNU General Public License v3.0** (`licenses/GPL-3.0.txt`) |
| Modifications | none — the binary is redistributed unmodified |

Tascam Notes invokes FFmpeg as a **separate process**; FFmpeg is not linked
into the application. The GPLv3 applies to the FFmpeg binary, not to the MIT
licensed code of Tascam Notes.

**Corresponding source.** FFmpeg is free software; you can obtain its complete
source code from:

- <https://ffmpeg.org/download.html#releases> (FFmpeg 9.0.2 source release)
- <https://www.gyan.dev/ffmpeg/builds/> (the build used for this binary)

The distributor of this copy offers, for three years from the date you
received it, to provide the complete corresponding source code of the bundled
FFmpeg build on request, at no charge beyond the cost of media and shipping.
Keep the `licenses/GPL-3.0.txt` text with any copy of the binary.

If you received a copy without the `licenses` folder, ask the distributor for
it — it is part of the distribution.

---

## Bundled components

The table lists the main components included in the Windows build and the
license under which each is distributed. Full license texts are in the
`licenses` folder next to this file.

| Component | Version | License | License text |
|---|---|---|---|
| Python runtime | 3.13 | PSF-2.0 | `licenses/PSF-2.0.txt` |
| Tcl/Tk | 8.6 | Tcl/Tk (BSD-style) | `licenses/TCL-TK.txt` |
| PyInstaller bootloader | 6.x | GPL-2.0 + bootloader exception | `licenses/PyInstaller.txt` |
| FFmpeg (via imageio-ffmpeg) | 9.0.2 | GPL-3.0 | `licenses/GPL-3.0.txt` |
| imageio-ffmpeg | 0.8.2 | BSD-2-Clause | `licenses/BSD-2-Clause.txt` |
| pystray | 0.19.5 | LGPL-3.0 | `licenses/LGPL-3.0.txt` |
| Pillow | 13.0.0 | HPND | `licenses/HPND.txt` |
| NumPy | 2.5.5 | BSD-3-Clause | `licenses/numpy-BSD-3-Clause.txt` |
| PyTorch | 2.15.0 | BSD-3-Clause | `licenses/torch-BSD-3-Clause.txt` |
| faster-whisper | 1.2.1 | MIT | `licenses/MIT.txt` |
| CTranslate2 | 4.9.2 | MIT | `licenses/MIT.txt` |
| OpenAI Whisper | 20250625 | MIT | `licenses/MIT.txt` |
| ONNX Runtime | 1.32.0 | MIT | `licenses/MIT.txt` |
| PyAV | 19.0.2 | BSD-3-Clause | `licenses/BSD-3-Clause.txt` |
| Hugging Face Hub | 2.6.0 | Apache-2.0 | `licenses/Apache-2.0.txt` |
| Tokenizers | 0.23.3 | Apache-2.0 | `licenses/Apache-2.0.txt` |
| tqdm | 4.70.1 | MPL-2.0 AND MIT | `licenses/MPL-2.0.txt` |
| requests | 2.34.2 | Apache-2.0 | `licenses/Apache-2.0.txt` |
| certifi | 2026.11.20 | MPL-2.0 | `licenses/MPL-2.0.txt` |
| charset-normalizer | 3.5.3 | MIT | `licenses/MIT.txt` |
| urllib3 | 2.8.0 | MIT | `licenses/MIT.txt` |
| idna | 3.21 | BSD-3-Clause | `licenses/BSD-3-Clause.txt` |
| PyYAML | 6.0.4 | MIT | `licenses/MIT.txt` |
| tiktoken | 0.14.0 | MIT | `licenses/MIT.txt` |
| regex | 2026.12.6 | Apache-2.0 | `licenses/Apache-2.0.txt` |
| filelock | 4.3.3 | Unlicense | `licenses/Unlicense.txt` |
| fsspec | 2026.9.0 | BSD-3-Clause | `licenses/BSD-3-Clause.txt` |
| SymPy | 1.14.0 | BSD-3-Clause | `licenses/BSD-3-Clause.txt` |
| NetworkX | 3.7 | BSD-3-Clause | `licenses/BSD-3-Clause.txt` |
| Jinja2 | 3.1.6 | BSD-3-Clause | `licenses/BSD-3-Clause.txt` |
| MarkupSafe | 3.0.4 | BSD-3-Clause | `licenses/BSD-3-Clause.txt` |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | `licenses/Apache-2.0.txt` |
| typing-extensions | 4.16.0 | PSF-2.0 | `licenses/PSF-2.0.txt` |
| colorama | 0.4.6 | BSD-3-Clause | `licenses/BSD-3-Clause.txt` |
| h11 | 0.16.0 | MIT | `licenses/MIT.txt` |
| hf-xet | 1.8.0 | Apache-2.0 | `licenses/Apache-2.0.txt` |
| click | 8.5.1 | BSD-3-Clause | `licenses/BSD-3-Clause.txt` |

Notes:

- **PyAV** wheels may bundle FFmpeg shared libraries. Those libraries are
  covered by the FFmpeg license (LGPL-2.1-or-later or GPL, depending on the
  build). See the PyAV and FFmpeg distributions for details; the
  `licenses/LGPL-2.1.txt` text is included for that case.
- **oneDNN**, **Intel OpenMP** and other libraries embedded in CTranslate2 or
  ONNX Runtime are covered by their own notices, included in the respective
  upstream distributions (Apache-2.0 and permissive licenses).
- **PyInstaller** is used only as a build tool. Its bootloader is included in
  the EXE under the GPL-2.0 bootloader exception, which does not affect the
  license of Tascam Notes.
- The **Whisper models** are not part of this distribution. They are downloaded
  by the user at runtime and are covered by their own licenses.

---

## Protocol attribution

The Wi-Fi protocol implemented in `wifi.py` was documented by the community in
the [openDR-Remote](https://github.com/dtgriscom/openDR-Remote) project
(GPL-2.0). Only protocol facts were used (TCP port 8010, `DR` packet format,
file table layout). The implementation in Tascam Notes is independent; no
openDR-Remote source code is copied into this project.

---

## No warranty

The third-party components are provided "as is", without warranty of any kind,
express or implied, including but not limited to the warranties of
merchantability, fitness for a particular purpose and non-infringement. See the
individual license texts for the exact terms.
