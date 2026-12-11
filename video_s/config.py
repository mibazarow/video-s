import json
import os
from dataclasses import dataclass, asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROJECT_CONFIG = PROJECT_ROOT / "config.json"
APP_CONFIG = Path.home() / "Library" / "Application Support" / "VIDEO-S" / "config.json"
DEFAULT_BASE = "http://192.168.1.122:8080/v1"
DEFAULT_MODEL = "Qwen4-35B-A3B"


def _path(value, base):
    p = Path(value).expanduser()
    return p if p.is_absolute() else (base / p)


@dataclass
class Config:
    root: Path = Path.home() / "Movies" / "MONTAZ"
    model: Path = PROJECT_ROOT / "models" / "ggml-large-v3.bin"
    llm_base: str = DEFAULT_BASE
    llm_model: str = DEFAULT_MODEL
    vision: bool = True
    offset: int = 3
    keep_default: float = 0.3
    keep_logical: float = 0.7
    remove_silence: bool = True
    remove_coughs: bool = True

    @classmethod
    def load(cls, path=None):
        data = {}
        for candidate in (APP_CONFIG, PROJECT_CONFIG, Path(path) if path else None):
            if candidate and Path(candidate).exists():
                data.update(json.loads(Path(candidate).read_text(encoding="utf-8")))
        env = os.environ
        root = env.get("VIDEO_S_ROOT", data.get("root", cls.root))
        model = env.get("VIDEO_S_WHISPER_MODEL", data.get("model", cls.model))
        return cls(
            root=_path(root, Path.home()),
            model=_path(model, PROJECT_ROOT),
            llm_base=env.get("VIDEO_S_LLM_BASE", data.get("llm_base", DEFAULT_BASE)),
            llm_model=env.get("VIDEO_S_LLM_MODEL", data.get("llm_model", DEFAULT_MODEL)),
            vision=str(env.get("VIDEO_S_VISION", data.get("vision", True))).lower() not in ("0", "false", "no", "off"),
            offset=int(env.get("VIDEO_S_OFFSET", data.get("offset", 3))),
            keep_default=float(env.get("VIDEO_S_KEEP_DEFAULT", data.get("keep_default", 0.3))),
            keep_logical=float(env.get("VIDEO_S_KEEP_LOGICAL", data.get("keep_logical", 0.7))),
            remove_silence=str(env.get("VIDEO_S_REMOVE_SILENCE", data.get("remove_silence", True))).lower() not in ("0", "false", "no", "off"),
            remove_coughs=str(env.get("VIDEO_S_REMOVE_COUGHS", data.get("remove_coughs", True))).lower() not in ("0", "false", "no", "off"),
        )

    def as_dict(self):
        out = asdict(self)
        out["root"] = str(self.root)
        out["model"] = str(self.model)
        return out
