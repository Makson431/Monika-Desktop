import json
import os
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXTERNAL = (
    Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT
)
if sys.platform == "darwin":
    data_home = Path.home() / "Library/Application Support"
else:
    key = "LOCALAPPDATA" if os.name == "nt" else "XDG_DATA_HOME"
    data_home = Path(os.environ.get(key) or Path.home() / ".local/share")
DATA = data_home / "MonikaDesktop"
MODEL = "qwen2.5:7b"
OLLAMA = "http://localhost:11434"
EDGE_VOICE = "ru-RU-SvetlanaNeural"
LIGHT_MODELS = ("qwen2.5:1.5b", "qwen2.5:3b", "qwen3:4b-instruct")
_model_cache = (0.0, MODEL)


async def chat_model(economy):
    """Keep the classifier and chat on the same installed model. Never pull weights."""
    global _model_cache
    if not economy:
        return MODEL
    if time.monotonic() < _model_cache[0]:
        return _model_cache[1]
    import httpx

    try:
        async with httpx.AsyncClient(base_url=OLLAMA, timeout=1.5, trust_env=False) as client:
            response = await client.get("/api/tags")
            response.raise_for_status()
            names = {item["name"] for item in response.json()["models"]}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return MODEL
    selected = next((name for name in LIGHT_MODELS if name in names), MODEL)
    _model_cache = (time.monotonic() + 90, selected)
    return selected


@dataclass
class Settings:
    size: int = 270
    volume: int = 75
    rate: int = 0
    glitches: int = 28
    motion: bool = True
    contextual: bool = True
    smart_memory: bool = True
    objects: bool = True
    vision: bool = True
    expressive: bool = True
    developer: bool = True
    games: bool = True
    temporary: bool = False
    wake_enabled: bool = False
    microphone_muted: bool = False
    review_dictation: bool = False
    microphone_id: str = ""
    tts: bool = True
    device: str = "cpu"
    speech_model: str = "small"
    assets: str = ""
    piper_model: str = ""
    music: str = ""
    economy: bool = True
    editor: str = "pycharm"
    code_directory: str = ""

    @property
    def assets_path(self):
        if self.assets:
            return Path(self.assets)
        adjacent = EXTERNAL / "assets"
        return adjacent if adjacent.is_dir() else ROOT / "assets"

    @classmethod
    def load(cls, directory=DATA):
        cfg = cls()
        try:
            raw = json.loads((directory / "settings.json").read_text("utf-8"))
        except (OSError, UnicodeError, ValueError):
            return cfg
        if not isinstance(raw, dict):
            return cfg
        for f in fields(cfg):
            value = raw.get(f.name)
            if type(value) is type(getattr(cfg, f.name)):
                setattr(cfg, f.name, value)
        for name, low, high in (
            ("size", 100, 520),
            ("rate", -45, 75),
            ("volume", 0, 100),
            ("glitches", 0, 100),
        ):
            setattr(cfg, name, min(high, max(low, getattr(cfg, name))))
        if sys.platform == "darwin" or cfg.device not in {"cpu", "cuda"}:
            cfg.device = "cpu"
        if cfg.speech_model not in {"small", "medium"}:
            cfg.speech_model = "small"
        if cfg.editor not in {"vscode", "pycharm"}:
            cfg.editor = "pycharm"
        return cfg

    def save(self, directory=DATA):
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=directory, delete=False
        ) as stream:
            temp = Path(stream.name)
            json.dump(asdict(self), stream, indent=2, ensure_ascii=False)
        try:
            temp.replace(directory / "settings.json")
        finally:
            temp.unlink(missing_ok=True)
