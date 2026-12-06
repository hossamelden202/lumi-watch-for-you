"""config.py - paths, environment defaults and the persisted user settings."""
import json
import os
import threading
from pathlib import Path

VERSION = "1.0.0"

DATA_DIR = Path(os.environ.get("LUMI_DATA", "/data"))
LIB_DIR = DATA_DIR / "library"
TMP_DIR = DATA_DIR / "tmp"
SETTINGS_PATH = DATA_DIR / "settings.json"
COOKIES_PATH = DATA_DIR / "cookies.txt"          # optional: drop a cookies.txt here for YouTube

def ensure_dirs():
    """Recreate the data folders if they vanished (e.g. someone deleted ./data while Lumi was running)."""
    for d in (DATA_DIR, LIB_DIR, TMP_DIR):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass


ensure_dirs()

# ---- environment defaults (docker-compose sets these) ------------------------------------
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
DEFAULT_MODEL = os.environ.get("LUMI_MODEL", "qwen2.5:3b")
DEFAULT_EMBED = os.environ.get("LUMI_EMBED_MODEL", "bge-m3")
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "")      # "" = auto (small on CPU, large-v3-turbo on GPU)
WHISPER_DIR = os.environ.get("WHISPER_CACHE", str(DATA_DIR / "whisper"))

# Chosen by the start script (start.sh / start.bat) through docker-compose; "remote" until told otherwise.
ENV_MODE = os.environ.get("LUMI_MODE", "").strip().lower()
ENV_REMOTE_URL = os.environ.get("LUMI_REMOTE_URL", "").strip()

# Happy defaults. The user should never *have* to touch any of these.
DEFAULT_SETTINGS = {
    "mode": ENV_MODE if ENV_MODE in ("local", "remote") else "remote",   # "remote" (any GPU you connect) | "local" (Ollama)
    "answer_language": "auto",       # auto | en | ar | egyptian
    "local_model": DEFAULT_MODEL,
    "max_minutes": 0,                # 0 = the whole video
    "remote_url": "",
    "remote_key": "",
    "remote_model": "",              # "" = auto-detect
    "remote_embed_model": "",        # "" = auto-detect
    "remote_asr": False,             # filled in by "Test connection"
}

_lock = threading.RLock()
_cache = None


def load_settings() -> dict:
    global _cache
    with _lock:
        if _cache is None:
            data = {}
            try:
                data = json.loads(SETTINGS_PATH.read_text("utf-8"))
            except Exception:
                pass
            _cache = {**DEFAULT_SETTINGS, **{k: v for k, v in data.items() if k in DEFAULT_SETTINGS}}
        return dict(_cache)


def save_settings(patch: dict) -> dict:
    global _cache
    with _lock:
        cur = load_settings()
        for k, v in (patch or {}).items():
            if k in DEFAULT_SETTINGS:
                cur[k] = v
        cur["mode"] = "remote" if cur.get("mode") == "remote" else "local"
        if cur["answer_language"] not in ("auto", "en", "ar", "egyptian"):
            cur["answer_language"] = "auto"
        try:
            cur["max_minutes"] = max(0, int(float(cur.get("max_minutes") or 0)))
        except (TypeError, ValueError):
            cur["max_minutes"] = 0
        if not str(cur.get("local_model") or "").strip():
            cur["local_model"] = DEFAULT_MODEL
        cur["remote_url"] = normalize_url(cur.get("remote_url", ""))
        _cache = cur
        ensure_dirs()
        tmp = SETTINGS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, indent=2), "utf-8")
        tmp.replace(SETTINGS_PATH)
        return dict(cur)


def apply_env_overrides() -> dict:
    """What the start script chose wins at every launch (the UI can still change it afterwards)."""
    patch = {}
    if ENV_MODE in ("local", "remote"):
        patch["mode"] = ENV_MODE
    if ENV_REMOTE_URL:
        patch["remote_url"] = ENV_REMOTE_URL
    if os.environ.get("LUMI_MODEL", "").strip():
        patch["local_model"] = os.environ["LUMI_MODEL"].strip()
    return save_settings(patch) if patch else load_settings()


def reset_settings() -> dict:
    global _cache
    with _lock:
        _cache = dict(DEFAULT_SETTINGS)
        SETTINGS_PATH.write_text(json.dumps(_cache, indent=2), "utf-8")
        return dict(_cache)


def normalize_url(url: str) -> str:
    """Forgiving: accepts 'abc.trycloudflare.com', trailing slashes, a pasted '/v1' suffix."""
    u = (url or "").strip().strip("<>\"'")
    if not u:
        return ""
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    u = u.rstrip("/")
    for suffix in ("/v1/chat/completions", "/v1", "/health", "/api"):
        if u.endswith(suffix):
            u = u[: -len(suffix)]
    return u.rstrip("/")


def public_settings() -> dict:
    s = load_settings()
    s["remote_key_set"] = bool(s.get("remote_key"))
    s.pop("remote_key", None)
    return s
