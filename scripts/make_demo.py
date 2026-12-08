"""Создаёт демо-устройство и конфиг для ручной проверки CLI (не входит в пакет)."""

import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.helpers import write_wav_with_bext

root = Path(os.environ["TEMP"]) / "tascam-demo"
if root.exists():
    shutil.rmtree(root)
device = root / "device" / "MUSIC"
write_wav_with_bext(
    device / "DR_0001.WAV", seconds=3.0, recorded_at=datetime(2025, 1, 15, 14, 30, 12)
)
write_wav_with_bext(
    device / "DR_0002.WAV", seconds=4.0, recorded_at=datetime(2025, 1, 15, 16, 5, 0)
)

config_text = f"""[device]
path = {json.dumps(str(root / "device"))}

[archive]
root = {json.dumps(str(root / "archive"))}

[whisper]
backend = "demo"
language = "ru"

[obsidian]
vault = {json.dumps(str(root / "vault"))}
folder = "Recordings"

[obsidian.tag_rules]
"демонстрационная" = ["demo-note"]

[app]
state_db = {json.dumps(str(root / "state.db"))}
log_file = {json.dumps(str(root / "app.log"))}
"""
(root / "config.toml").write_text(config_text, encoding="utf-8")
print(root)
