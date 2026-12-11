# tascam-notes

**Version 0.1.1**

Automatic pipeline for the **Tascam DR-22WL** recorder:

```
recorder (USB)  ->  PC archive  ->  transcription  ->  Obsidian note
  MUSIC/*.WAV       SHA-256,        faster-whisper     YAML + Markdown
                    lossless        / OpenAI API       + timestamps + tags
```

The app detects the recorder as a USB drive, copies only new files, transcribes
speech locally (or in the cloud), builds a structured note and writes it to your
vault. Recordings on the recorder are **never deleted** without a separate
explicit command.

The DR-22WL and DR-44WL use the same DR Control protocol family. The DR-22WL
is verified over USB and against a protocol emulator; the DR-44WL has not been
tested on real hardware yet. This is not an official TASCAM product — see
[Licenses and legal information](#licenses-and-legal-information).

---

## Features

- **Sync**: auto-detect the recorder by volume label/folders, copy with SHA-256
  verification, deduplicate by content, keep a SQLite log.
- **Reliability**: copy via `.part` + `os.replace`, re-check the hash, never
  overwrite someone else's files (suffixes ` (2)`, ` (3)`).
- **Recording date**: read from WAV chunks (`bext` / iXML / `LIST INFO`), then
  from the filename, and only then from mtime — FAT time over USB is often wrong.
- **Transcription**: `faster-whisper` (default), `openai-whisper`, the OpenAI
  cloud API for long files, `demo` for pipeline checks.
- **Timestamps**: every segment is stored in JSON and included in the note.
- **Obsidian**: YAML frontmatter, keyword-based tags, links to same-day notes,
  safe filenames, atomic writes.
- **Local LLM (optional)**: Ollama generates a title, summary and tags — no
  cloud and no API keys.
- **GUI**: modern Tkinter interface with light and dark themes; settings,
  processing, status and Wi-Fi in a single window.
- **Tray**: closing the window does not quit the app — it stays in the
  notification area and keeps working. Exit via the tray icon menu.
- **Ready-to-use build**: `TascamNotes.exe` (portable folder) and
  `TascamNotesSetup.exe` (installer with shortcuts and an entry in
  "Apps & features").
- **Autostart and timer**: launch the GUI at Windows sign-in and process new
  recordings every N minutes through Task Scheduler.
- **Wi-Fi (experimental)**: list and download files directly from the recorder
  using the DR Control protocol (port 8010). The recorder address is saved in
  the config; autodiscovery verifies the saved address and falls back to
  scanning the local network. Files already present in the archive are not
  downloaded again — matching is done by filename, even if the state database
  was lost.
- **No surprises**: deleting from the recorder is only possible with
  `prune-device --confirm` and a repeated hash check.

---

## Requirements

| Component | Purpose |
|---|---|
| Python 3.11+ | the package itself (`tomllib`, modern syntax) |
| Python 3.11–3.13 | recommended for `faster-whisper`/`openai-whisper` |
| ffmpeg | MP3 and splitting long files (installed automatically via `imageio-ffmpeg`) |
| Tkinter | graphical interface (bundled with the python.org installer) |
| pystray + Pillow | system tray icon (optional, included in the EXE) |
| Obsidian | to use the generated notes |

> **A note about Python 3.13+.** Wheels for `ctranslate2` (faster-whisper's
> engine) and `torch` are sometimes published later for the newest Python
> versions. The project's build environment uses Python 3.13 (`.venv313`) and
> works, but if `pip install faster-whisper` cannot find a package, create a
> venv on Python 3.11/3.12:
>
> ```powershell
> py -0p                      # list installed Python versions
> py -3.12 -m venv .venv
> .venv\Scripts\activate
> python -m pip install -U pip
> pip install -e ".[faster]"
> ```
>
> Check the environment with `tascam-notes doctor`. The `demo` and `openai-api`
> backends work on any Python version.

`ffmpeg` is installed automatically as a dependency of `imageio-ffmpeg`; if a
system `ffmpeg` is already in `PATH`, the app prefers it. ffmpeg is required for
MP3 and for cloud splitting.

> The ffmpeg binary bundled by the current `imageio-ffmpeg` package is a GPLv3
> build. See [Licenses and legal information](#licenses-and-legal-information)
> before redistributing the EXE.

---

## Installation

```powershell
cd tascam-notes
py -3.12 -m venv .venv
.venv\Scripts\activate

python -m pip install -U pip
pip install -e ".[faster]"      # local transcription
# or: pip install -e ".[cloud]"  # OpenAI cloud
# or: pip install -e .           # sync + demo only
```

Create a config:

```powershell
tascam-notes init-config
# the file appears at %APPDATA%\tascam-notes\config.toml
```

Open it and set at least:

```toml
[obsidian]
vault = "C:\\Users\\One\\Documents\\MyVault"

[archive]
root = "D:\\Audio\\TascamArchive"
```

The full parameter list with comments is in
[`config.example.toml`](config.example.toml).

Check the setup:

```powershell
tascam-notes doctor
```

---

## Graphical interface

The easiest way is to double-click **`run.cmd`** (or `tascam-notes.cmd`) in the
project folder. The window lets you:

- choose the archive folder, the Obsidian vault and the recorder path;
- choose the transcription backend, model and language;
- check the environment and detect the recorder;
- press **«Запустить всё»** (“Run everything”) to sync, transcribe and build
  notes;
- view recording status and the log;
- switch between light and dark themes with the button in the header;
- work with Wi-Fi: save the address, find the recorder automatically, list
  files and download new ones;
- open **«О программе»** (“About”) in the header for the version, the TASCAM
  disclaimer and a button that opens the bundled `licenses` folder.

The interface itself is in Russian. The selected theme is stored as
`app.theme` in the config and restored on the next launch.

By default, closing the window hides the app to the tray. To quit completely,
click the notification-area icon and choose **«Выход»** (“Exit”). This behaviour
can be disabled on the **«Автозапуск и таймер»** (“Autostart and timer”) tab.

On first launch the config is created automatically at
`%APPDATA%\tascam-notes\config.toml`, so the “configuration not found” error no
longer blocks startup. If `run.cmd` is launched with arguments, it behaves as
the CLI.

The same window can be opened with:

```powershell
tascam-notes gui
python main.py            # from an IDE/debugger, opens the GUI
```

Ready-made launch configurations are available in VS Code
(`.vscode/launch.json`): “Tascam Notes: GUI”, “Tascam Notes: status”,
“Tascam Notes: tests”. `src/tascam_notes/cli.py` can also be run directly from
the debugger — it adds the package to the path itself.

---

## Building the EXE and the installer

The build runs in a separate `.venv313` environment (it contains PyInstaller,
Pillow, pystray and the transcription backends):

```powershell
cd tascam-notes
.venv313\Scripts\python.exe -m pip install -e ".[build,faster]"
powershell -ExecutionPolicy Bypass -File scripts\build-exe.ps1
```

Output:

- `dist\TascamNotes\TascamNotes.exe` — portable build (starts immediately,
  creates its config on first launch; the folder can be renamed or moved);
- `dist\TascamNotesSetup.exe` — installer (built with the `-Installer` flag):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-exe.ps1 -Installer
```

The installer copies the app to
`%LOCALAPPDATA%\Programs\Tascam Notes`, creates Start Menu and Desktop
shortcuts and adds an entry to “Apps & features”. User settings and the state
database live separately in `%APPDATA%` and `%LOCALAPPDATA%\tascam-notes`, so
upgrading the app does not touch them.

The first launch of the built EXE may take 20–40 seconds while Windows checks
the large transcription libraries. Subsequent launches are noticeably faster.
If antivirus blocks the build, add the `dist` folder to its exclusions.

The icon is generated by `scripts\make_icon.py`; PyInstaller specs live in the
`packaging` folder.

---

## Autostart and timer

The GUI has an **«Автозапуск и таймер»** tab:

- **«Запускать Tascam Notes при входе в Windows»** (“Launch Tascam Notes at
  Windows sign-in”) creates a hidden VBS script in the user's Startup folder
  (no administrator rights and no console window).
- **«Автоматически обрабатывать новые записи»** (“Process new recordings
  automatically”) creates a Task Scheduler task: every N minutes it runs `run`
  (archive + transcription + notes) or only `sync`.
- **«Применить»** (“Apply”) creates/removes the tasks, **«Обновить статус»**
  (“Refresh status”) shows their state and next run time.

The same from the command line:

```powershell
tascam-notes autostart on            # launch the GUI at Windows sign-in
tascam-notes autostart off
tascam-notes autostart status

tascam-notes autosync on --interval 15   # every 15 minutes
tascam-notes autosync on --interval 30 --sync-only
tascam-notes autosync off
tascam-notes autosync status
```

Notes:

- The PC must be on and the user signed in; the task runs as your account
  without administrator rights.
- The recorder must be connected over USB. Wi-Fi is not used in the background:
  you have to join the recorder's network manually.
- Launch goes through `pythonw.exe`, so there is no console window. Errors are
  written to `%LOCALAPPDATA%\tascam-notes\logs\app.log` and to
  `logs\scheduler.log` if you use `scripts\daily.ps1`.
- If the laptop was asleep, the next run happens after wake-up.

---

## Quick start

1. Connect the recorder with a cable — the DR-22WL appears as a USB mass
   storage drive (usually with the `DR-22WL` label and `MUSIC` / `UTILITY`
   folders).
2. Make sure the files are visible:

   ```powershell
   tascam-notes scan            # or: tascam-notes scan --device D:\
   ```

3. Run the full pipeline:

   ```powershell
   tascam-notes run
   ```

   You can also double-click `run.cmd` in the project folder: without arguments
   it opens the GUI, with arguments it runs the `run` command.

4. Notes appear in `<vault>\Recordings\`.

If the Whisper model is not installed yet, set `backend = "demo"` in the config
— the whole pipeline (copy, timestamps, note) works without a model. This is
also handy for checking settings.

---

## Commands

| Command | What it does |
|---|---|
| `tascam-notes gui` | graphical interface (does not require an existing config) |
| `tascam-notes autostart on\|off\|status` | launch the GUI at Windows sign-in |
| `tascam-notes autosync on\|off\|status` | process new recordings on a timer |
| `tascam-notes doctor` | checks Python, paths, ffmpeg, backend, recorder |
| `tascam-notes device` | shows the detected recorder and file count |
| `tascam-notes scan` | table of files on the device and their status |
| `tascam-notes sync` | copies new files to the archive (`--dry-run`, `--force`) |
| `tascam-notes transcribe` | transcribes the archive (`--file REC_0042`, `--force`) |
| `tascam-notes notes` | rebuilds notes from existing JSON transcripts |
| `tascam-notes run` | everything: sync + transcribe + notes |
| `tascam-notes status` | database state and recent recordings |
| `tascam-notes prune-device --confirm` | **deletes** already archived files from the recorder |
| `tascam-notes wifi-scan` | (experimental) list files over Wi-Fi |
| `tascam-notes wifi-sync` | (experimental) download new files over Wi-Fi into the archive |
| `tascam-notes wifi-sync --process` | (experimental) Wi-Fi → archive → transcription → note |
| `tascam-notes wifi-download N` | (experimental) download one file over Wi-Fi |
| `tascam-notes init-config` | creates a starter `config.toml` |

Global flags: `-c PATH` (config), `-v` (verbose logging).
The log is written to `%LOCALAPPDATA%\tascam-notes\logs\app.log`.

---

## How sync works

- Folders listed in `device.folders` are scanned (`MUSIC`, `REC`, `RECORD`,
  `$RECORD`).
- A recording's key is a relative path like `MUSIC/DR_0001.WAV`, so changing
  the drive letter does not break anything.
- A new file is hashed (SHA-256) and copied to
  `<archive.root>/<year>/<month>/<name>` (the `archive.layout` template).
- If the same hash already exists under another name, the file is marked
  `duplicate` and not copied again.
- If a name is taken by different content, ` (2)`, ` (3)` is appended.
- After copying, the hash is verified once more (can be disabled with
  `archive.verify`).
- Re-running does not copy files that are already known. `--force` re-reads
  everything.
- **Nothing is deleted from the recorder.** Only `prune-device --confirm`, and
  only after re-checking size and SHA-256 of both the archive copy and the
  original.

State is stored in SQLite (`app.state_db`): statuses `discovered`, `copied`,
`duplicate`, `transcribed`, `noted`, `error`, `pruned`, paths and error text.

### Tascam DR-22WL / DR-44WL specifics

- Recordings live in `MUSIC`; the service folder `UTILITY` is not scanned.
  If you use another folder, add it to `device.folders`.
- File names are configured on the recorder: `<prefix>_0001.WAV`, where the
  prefix is a custom word or a date. The scanner does not care about the name;
  it takes all WAV/MP3 files. The date is extracted from the name if present,
  otherwise from `bext`, otherwise from mtime.
- The recording date/time comes from `bext`/iXML inside the WAV file. This is
  more reliable than mtime: FAT32 and copying can shift time.
- **Wi-Fi (experimental)**: the recorder can serve files over the DR Control
  protocol (TCP 8010). `wifi-scan` and `wifi-download` read the list and
  download a file without deleting anything. See the “Wi-Fi” section.
  USB remains the primary path: it is faster and does not drain the recorder.
- Always use “Safely Remove Hardware” in Windows before unplugging the cable.

### Wi-Fi (experimental)

The DR Control protocol was reverse-engineered by the community
([openDR-Remote](https://github.com/dtgriscom/openDR-Remote)): the recorder
creates an access point, the PC joins it, and data is exchanged as binary
packets with the `DR` signature over TCP port `8010`.

1. Enable Wi-Fi on the recorder in **TO DEVICE** mode (access point).
2. Connect the computer to the recorder's network (the password is shown on
   its screen).
3. List files, download one file, or fetch everything new:

   ```powershell
   tascam-notes wifi-scan
   tascam-notes wifi-download 8 --out D:\Audio\incoming
   tascam-notes wifi-sync --dry-run     # what would be downloaded
   tascam-notes wifi-sync               # download and place into the archive
   tascam-notes wifi-sync --process     # download + transcribe + notes
   ```

   `--process` runs the whole chain in one go: after downloading it
   immediately transcribes new recordings and builds Obsidian notes.

`wifi-sync` downloads files into a temporary `MUSIC` folder, runs them through
the same code as USB (SHA-256, deduplication, dates from WAV), and only then
removes the temporary copy. Before downloading, filenames are compared with the
actual archive contents (and the state database): if a recording is already in
the archive, it is skipped. That is why restarting the app does not download
anything twice, and recordings that already arrived over USB are not
duplicated.

Autodiscovery checks the saved address, the default gateway, `192.168.1.1` and
the local `/24` subnet, then confirms a candidate with a `DR` handshake. If the
saved address does not respond, the search continues across the network — even
when the config contains `192.168.1.1` (a common case: that is the home
router's address). With `autodiscover = true`, the discovered address is saved
to the config. The `--host` and `--port` flags still override the config and
disable autodiscovery for that run.

On the GUI's **«Wi-Fi»** tab you can edit and save the address and find the
recorder automatically; the discovered address is filled into the field.

Downloads go to a temporary `.part` file and are then renamed; the size is
checked against the file table.

What is implemented: handshake, file table, download by index, FAT recording
date and automatic transfer into the archive via `wifi-sync`. What is missing:
delete and rename over Wi-Fi (intentionally). Live hardware verification on the
DR-22WL has not been performed yet: the protocol is covered by tests with a
recorder emulator and compared against public pcap captures, but the table
terminator may differ on some firmware versions. If `wifi-scan` hangs, send the
log and we will fix the parser.

---

## Transcription

### Locally (default)

```toml
[whisper]
backend = "faster-whisper"
model = "small"          # tiny / base / small / medium / large-v3
language = "ru"          # "auto" — automatic detection
device = "auto"          # cpu / cuda
compute_type = "int8"    # for GPU: float16 or int8_float16
vad = true
```

The model is downloaded on first use (internet is needed once). Rough guidance
for Russian speech on CPU: `small` is a reasonable balance, `medium` is
noticeably more accurate and slower, `large-v3` is the best but needs a lot of
RAM/VRAM.

Another language: `language = "en"` or `"auto"`.

### If the transcription is inaccurate

- **Use a bigger model.** `tiny` is good for quick checks, but often confuses
  endings and names in Russian. Start with `small`; for important meetings use
  `medium`.
- **Set a hint.** The GUI has a “Hint” field; in the config it is
  `whisper.initial_prompt`. List names, terms and the meeting topic:
  ```toml
  initial_prompt = "Project Tascam meeting, participants: Ivan, Maria, Sergey. Terms: Obsidian, Whisper, recorder DR-22WL."
  ```
- **Specify the language explicitly** (`language = "ru"`) instead of `auto` if
  the recording is in Russian.
- **Check the recording.** Whisper handles noise, echo and distant speech
  worse. On the recorder, choose mono/stereo according to the sound source.
- **For faster-whisper**, try `beam_size = 5` (already the default), `vad =
  true` and `compute_type = "float16"` if you have a GPU.
- **Long pauses** can be cut, but `vad = true` usually handles them.

### Cloud (OpenAI)

```toml
[whisper]
backend = "openai-api"
language = "ru"

[cloud]
model = "whisper-1"
api_key_env = "OPENAI_API_KEY"
max_upload_mb = 24
chunk_seconds = 600
```

```powershell
$env:OPENAI_API_KEY = "sk-..."
tascam-notes transcribe --file REC_0042
```

Files larger than the limit are automatically split by ffmpeg; timestamps are
merged with an offset. The key is never written to the config — only the
environment variable name is.

### Yandex SpeechKit

**TODO** for now: it needs an async API plus Object Storage. The backend is
registered but returns a clear error when selected. For long recordings use
`faster-whisper` or the OpenAI API.

### Diarization (who spoke)

**TODO.** Segments already have a `speaker` field (in JSON and in the note
rendering), but speaker detection is not implemented. If you enable
`whisper.diarization = true`, the note gets an explicit note about it instead of
silently losing information.

---

## Local model for notes (Ollama)

Transcription is already fully local. Optionally, you can ask a local LLM
(e.g. `qwen3.6:35b-a3b` in Ollama) to suggest a title, a short summary and tags.
No API keys or internet are required.

```powershell
ollama serve                 # if not running yet
ollama pull qwen3.6:35b-a3b  # once
```

```toml
[llm]
enabled = true
backend = "ollama"
base_url = "http://127.0.0.1:11434"
model = "qwen3.6:35b-a3b"
timeout = 120.0
max_transcript_chars = 12000
add_title = true
add_summary = true
add_tags = true
```

What changes in the note:

- the title and filename come from `title` if the model suggested one;
- a `## Summary` block and a `summary` frontmatter field appear;
- model tags are added to `default_tags` and `tag_rules` (normalised:
  lowercase, spaces → hyphen, leading `#` removed);
- frontmatter gets `enriched_with: "<model-name>"`.

If Ollama is not running, the model is not downloaded, or it returns garbage,
the app logs a warning and builds a regular note — the pipeline does not crash.
The model is called only when creating a note; existing notes are left alone
unless you pass `--force`.

> Large models like 35B need a lot of RAM/VRAM; on a weak machine use a smaller
> model (`qwen3:8b`, `llama3.1:8b`, etc.) or keep `enabled = false`.

---

## Obsidian note

Example (abridged):

```markdown
---
title: "Quarterly planning meeting"
date: 2025-01-15
time: "14:30"
duration: "00:45:12"
duration_seconds: 2712
source_file: "REC_0042.WAV"
device: "Tascam DR-22WL"
type: "audio-note"
tags:
  - recording
  - auto-transcribed
  - meeting
language: "ru"
transcribed_with: "faster-whisper/small"
audio_archive: "D:\\Audio\\TascamArchive\\2025\\01\\REC_0042.WAV"
sha256: "…"
segments: 87
created: "2025-01-15T15:20:03"
aliases: []
---

# Quarterly planning meeting

> [!info]- Recording details
> - **Date:** 2025-01-15 14:30
> - **Duration:** 00:45:12
> - **File:** `REC_0042.WAV`
> - **Transcription:** `faster-whisper/small`
> - **Language:** ru

## Start of recording

…

## Transcript

- **00:00:00** The meeting started, everyone joined.
- **00:00:12** We discussed the quarterly work plan.
- **00:01:35** Assigned owners and deadlines.

## Related

- [[2025-01-15 10-00 - Quarterly plan]] — Quarterly plan
```

Settings:

| Parameter | Value |
|---|---|
| `filename_template` | `{{date}}`, `{{time}}`, `{{title}}`, `{{slug}}`, `{{source}}` |
| `default_tags` | base tags |
| `tag_rules` | keyword → list of tags |
| `include_summary` | short excerpt at the top |
| `timestamps_table` | duplicate the transcript as a table |
| `link_same_day` | links to notes from the same day |
| `embed_audio` + `audio_link_prefix` | insert `![[...]]` for the audio file |

`time` in filenames is `14-30` (colons are forbidden in Windows filenames).
If two recordings have the same date/time and title, the second gets ` (2)`.
Re-running does not overwrite existing notes without `--force`.

> An audio link in a note works only if the file is available inside the vault
> (for example via `audio_link_prefix = "Attachments/"` and your archive sync)
> or if Obsidian can open an absolute path. Insertion is disabled by default.

---

## Automation (Windows Task Scheduler)

The main way is the **«Автозапуск и таймер»** tab in the GUI or the
`tascam-notes autostart` / `tascam-notes autosync` commands (see above).

If you need a daily run at a fixed time, there is a separate script.
`scripts/daily.ps1` runs `run` with your config and venv. To register a daily
run at 19:00:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register-task.ps1 -Time 19:00
```

Or manually:

```powershell
schtasks /Create /SC DAILY /TN "Tascam Notes Daily" /ST 19:00 ^
  /TR "powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\path\to\tascam-notes\scripts\daily.ps1"
```

The task is called **Tascam Notes Daily** and does not conflict with the
interval task **Tascam Notes Sync** from the GUI/CLI.

The recorder must be connected and in storage mode. If it is not present, `run`
exits with code 3 and writes to the log — that is normal for a scheduled task.
You can also trigger it at sign-in (`-Trigger` in the script is easy to change).

---

## Diagnostics

```powershell
tascam-notes doctor
tascam-notes status
Get-Content "$env:LOCALAPPDATA\tascam-notes\logs\app.log" -Tail 50
```

| Symptom | Solution |
|---|---|
| `Error 1` when launched from the debugger | run `main.py` (or the “Tascam Notes: GUI” launch configuration); `cli.py` is fixed too |
| `Error 2: Configuration not found` | run `run.cmd` without arguments or `tascam-notes gui` — the config is created automatically |
| Autosync does not fire | check `tascam-notes autosync status`, make sure the recorder is connected over USB and the PC is not asleep; log: `%LOCALAPPDATA%\tascam-notes\logs\app.log` |
| Autostart does not open the GUI | check `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Tascam Notes.vbs`; enable it again |
| `Recorder not found` | check USB Mass Storage mode, volume label, `device.path` |
| `faster-whisper` will not install | use a venv on Python 3.11/3.12, `pip install -e ".[faster]"` |
| `faster-whisper` cannot download the model (HuggingFace timeout) | `pip install -e ".[whisper]"` and `backend = "openai-whisper"`; the model is downloaded from a different CDN |
| `ffmpeg not found` | `pip install imageio-ffmpeg` or put ffmpeg in `PATH` (for openai-whisper the app creates `ffmpeg.exe` itself) |
| MP3 without duration | ffmpeg is required |
| Cyrillic shows as `????` in the console | use Windows Terminal; files are still UTF-8 |
| The note was not created | `tascam-notes status`, check the `error` field; retry with `notes --force` |
| The recording date is wrong | check `bext`; if absent, mtime/filename is used |
| Path longer than 260 characters | enable `LongPathsEnabled` in Windows or shorten the vault path |

Exit codes: `0` — success, `1` — processing errors, `2` — config/arguments,
`3` — recorder not found, `130` — interrupted.

---

## Project structure

```
src/tascam_notes/
  cli.py          commands and output
  gui.py          graphical interface (Tkinter, themes, tray)
  automation.py   autostart and Windows Task Scheduler
  config.py       dataclass schema + TOML (read/write)
  db.py           SQLite state
  device.py       recorder detection and scanning
  sync.py         copying, deduplication, prune
  wavmeta.py      bext/iXML/INFO, dates from filenames
  audio.py        ffmpeg, duration, splitting
  transcribe/     faster-whisper, openai-whisper, OpenAI API, demo
  llm.py          local enrichment via Ollama
  wifi.py         experimental Wi-Fi client (TCP 8010)
  wifi_sync.py    Wi-Fi -> temp folder -> shared archive
  notes.py        YAML frontmatter + Markdown
  pipeline.py     orchestration
  doctor.py       diagnostics
tests/            115 tests (unittest, no network or models; includes license checks)
scripts/          daily.ps1, register-task.ps1, make_demo.py, build-exe.ps1
assets/           application icon
packaging/        PyInstaller specs and the installer
licenses/         third-party license texts (GPL, LGPL, MIT, ...)
THIRD_PARTY_NOTICES.md  component list, FFmpeg source offer, TASCAM disclaimer
main.py           IDE/debugger entry point (GUI by default)
run.cmd           double-click: GUI; with arguments: CLI
tascam-notes.cmd  GUI only
.vscode/          ready-made launch and test configurations
```

Tests:

```powershell
$env:PYTHONPATH="src"
python -m unittest discover -s tests -t . -v
```

---

## Licenses and legal information

- The project's own code is distributed under the **MIT** license (see
  `LICENSE`). The full texts of all third-party licenses are bundled in the
  `licenses` folder, and the summary is in `THIRD_PARTY_NOTICES.md`.
- **Every binary build includes these files**: `dist\TascamNotes\licenses`,
  `dist\TascamNotes\THIRD_PARTY_NOTICES.md`, and the same files inside
  `TascamNotesSetup.exe` (they are copied into the installation directory).
  The **«О программе»** (“About”) dialog opens the `licenses` folder directly.
- The **Wi-Fi protocol** was reverse-engineered by the community in the
  [openDR-Remote](https://github.com/dtgriscom/openDR-Remote) project
  (GPL-2.0). Only protocol facts are used here (port, packet format, file
  table); the implementation in `wifi.py` was written independently and no
  openDR-Remote code was copied. The attribution is repeated in
  `THIRD_PARTY_NOTICES.md`.
- **FFmpeg**: the build ships `ffmpeg-win-x86_64-v9.0.2.exe` from
  `imageio-ffmpeg`, compiled by gyan.dev with `--enable-gpl
  --enable-version3`, i.e. under **GPLv3** (`licenses/GPL-3.0.txt`). The binary
  is unmodified. The app runs ffmpeg as a separate process, so the MIT code of
  Tascam Notes is not a derivative work. Source code:
  [ffmpeg.org releases](https://ffmpeg.org/download.html#releases) and
  [gyan.dev builds](https://www.gyan.dev/ffmpeg/builds/). The distributor also
  offers, for three years from the date of receipt, to provide the complete
  corresponding source of the bundled build on request (`THIRD_PARTY_NOTICES.md`
  contains the exact wording).
- Other bundled components and their licenses:
  **pystray** — LGPLv3, **Pillow** — HPND, **PyInstaller bootloader** —
  GPL-2.0 with a bootloader exception, **Python** — PSF-2.0,
  **Tcl/Tk** — Tcl/Tk license, **NumPy/PyTorch/PyAV** — BSD-3-Clause,
  **faster-whisper/CTranslate2/ONNX Runtime** — MIT,
  **Hugging Face Hub/Tokenizers** — Apache-2.0, **certifi/tqdm** — MPL-2.0.
  The complete table with versions and license files is in
  `THIRD_PARTY_NOTICES.md`.
- **TASCAM** is a trademark of TEAC Corporation. This project is not an
  official TASCAM product and is not affiliated with or endorsed by
  TEAC/TASCAM; DR-22WL and DR-44WL are mentioned only to describe
  compatibility. The same disclaimer is shown in the **«О программе»** dialog
  and in the installer.
- Recordings belong to their authors; when recording other people, follow
  local consent and privacy laws.

---

## Limitations and plans

- Wi-Fi: read and download only; delete/rename are not supported. Live hardware
  verification on the DR-22WL has not been performed yet — the protocol is
  covered by an emulator and public pcap captures. DR-44WL compatibility is
  expected but untested.
- Speaker diarization is TODO (the `speaker` field is reserved).
- Yandex SpeechKit is TODO (needs an async API + Object Storage).
- Automatic deletion from the recorder is intentionally absent.
- The installer and tray have been tested on Windows 11; other Windows versions
  may look slightly different.
