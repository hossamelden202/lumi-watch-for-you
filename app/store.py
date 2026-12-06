"""store.py - the "shelf": one JSON (+ optional .npy embeddings) per analysed video."""
import json
import os
import re
import threading
import time
from typing import Optional

import numpy as np

from . import config

_lock = threading.RLock()


def _p(vid: str, ext: str = "json"):
    if not re.fullmatch(r"[a-f0-9]{8,32}", vid or ""):
        raise KeyError("bad id")
    return config.LIB_DIR / f"{vid}.{ext}"


def save(rec: dict):
    config.ensure_dirs()
    with _lock:
        path = _p(rec["id"])
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rec, ensure_ascii=False), "utf-8")
        os.replace(tmp, path)


def load(vid: str) -> Optional[dict]:
    try:
        return json.loads(_p(vid).read_text("utf-8"))
    except (OSError, ValueError, KeyError):
        return None


def delete(vid: str) -> bool:
    ok = False
    for ext in ("json", "npy"):
        try:
            _p(vid, ext).unlink()
            ok = True
        except (OSError, KeyError):
            pass
    return ok


def save_emb(vid: str, arr: np.ndarray):
    config.ensure_dirs()
    with _lock:
        tmp = config.LIB_DIR / f"{vid}.tmp.npy"
        np.save(tmp, arr.astype(np.float16))
        os.replace(tmp, _p(vid, "npy"))


def load_emb(vid: str) -> Optional[np.ndarray]:
    try:
        return np.load(_p(vid, "npy")).astype(np.float32)
    except (OSError, ValueError, KeyError):
        return None


def card(rec: dict) -> dict:
    """The light version shown on the shelf."""
    return {k: rec.get(k) for k in ("id", "title", "emoji", "duration", "language", "created",
                                    "source_kind", "color")} | {
        "chapters": len(rec.get("chapters", [])),
        "parts": sum(len(c.get("parts", [])) for c in rec.get("chapters", [])),
    }


def list_cards() -> list:
    out = []
    for f in config.LIB_DIR.glob("*.json"):
        try:
            out.append(card(json.loads(f.read_text("utf-8"))))
        except Exception:
            continue
    out.sort(key=lambda c: c.get("created") or 0, reverse=True)
    return out


def new_id() -> str:
    import uuid
    return uuid.uuid4().hex[:16]


def now() -> float:
    return time.time()
