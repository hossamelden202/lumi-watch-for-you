"""
llm.py - Lumi's "brain".

One OpenAI-compatible client that talks to
  * Ollama on this machine / in docker  (default, qwen2.5:3b)       -> OLLAMA_URL/v1
  * ANY remote OpenAI-compatible server (Lumi worker notebook on Kaggle/Colab, vLLM, Ollama on a
    cloud box, ...)                                                  -> remote_url/v1
and wraps every call in the language guard (see langguard.py) so Chinese never reaches the UI.
"""
import json
import re
import threading
import time
from typing import Callable, Iterator, List, Optional

import httpx
import numpy as np

from . import config, langguard as lg


class BrainError(RuntimeError):
    """An error whose message is safe and helpful to show to the user."""


class BadRequest(Exception):
    pass


class Retryable(Exception):
    pass


class Cancelled(Exception):
    pass


# ----------------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------------
_client = httpx.Client(timeout=httpx.Timeout(connect=15.0, read=900.0, write=120.0, pool=30.0),
                       follow_redirects=True)


def headers(key: str = "") -> dict:
    h = {"Content-Type": "application/json", "ngrok-skip-browser-warning": "1", "User-Agent": "Lumi/1"}
    if key:
        h["Authorization"] = f"Bearer {key}"
    return h


def parse_json(text):
    """Pull a JSON object out of an LLM answer. None when impossible."""
    if text is None:
        return None
    if isinstance(text, (dict, list)):
        return text
    text = str(text).strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    for a, b in (("{", "}"), ("[", "]")):
        i, j = text.find(a), text.rfind(b)
        if i != -1 and j > i:
            try:
                return json.loads(text[i:j + 1])
            except Exception:
                pass
    return None


def word_chunks(text: str, n: int = 3) -> Iterator[str]:
    """Re-stream a finished text a few words at a time (keeps whitespace)."""
    parts = re.findall(r"\S+\s*", text)
    for i in range(0, len(parts), n):
        yield "".join(parts[i:i + n])


def friendly_http_error(e: Exception, where: str) -> str:
    if isinstance(e, httpx.ConnectError):
        return f"I couldn't reach {where}. Is it running?"
    if isinstance(e, httpx.TimeoutException):
        return f"{where} took too long to answer. If it's a remote GPU, check the notebook is still running."
    return f"Problem talking to {where}: {type(e).__name__}: {str(e)[:200]}"


# ----------------------------------------------------------------------------------------
# Local Ollama model manager (downloads the brain on first start, with progress for the UI)
# ----------------------------------------------------------------------------------------
STATE = {"state": "starting", "message": "Lumi is waking up...", "download": None}
_state_lock = threading.Lock()
_ensure_thread: Optional[threading.Thread] = None


def _set_state(**kw):
    with _state_lock:
        STATE.update(kw)


def ollama_tags() -> List[str]:
    r = _client.get(config.OLLAMA_URL + "/api/tags", timeout=5)
    r.raise_for_status()
    return [m.get("name", "") for m in r.json().get("models", [])]


def ollama_has(model: str, names: List[str]) -> bool:
    return model in names or (":" not in model and f"{model}:latest" in names)


def _pull(model: str, label: str):
    best = {"total": 0, "pct": 0.0}
    _set_state(state="downloading", message=f"Downloading {label}...",
               download={"model": model, "label": label, "pct": 0.0})
    with _client.stream("POST", config.OLLAMA_URL + "/api/pull", json={"name": model, "stream": True},
                        timeout=httpx.Timeout(connect=15, read=3600, write=30, pool=30)) as r:
        if r.status_code >= 400:
            raise BrainError(f"Ollama refused to download '{model}' (HTTP {r.status_code}). "
                             "Check the model name in Settings > Advanced.")
        for line in r.iter_lines():
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("error"):
                raise BrainError(f"Ollama could not download '{model}': {d['error']}")
            total, done = d.get("total") or 0, d.get("completed") or 0
            if total and total >= best["total"] * 0.5:    # follow the big layer, ignore tiny ones
                best["total"] = max(best["total"], total)
                best["pct"] = round(100.0 * done / total, 1)
            _set_state(message=f"Downloading {label}...",
                       download={"model": model, "label": label, "pct": best["pct"],
                                 "status": d.get("status", "")})


def ensure_local_models(wait_forever: bool = True):
    """Blocks until Ollama is reachable and both models are present. Runs in a thread."""
    s = config.load_settings()
    want = [(s["local_model"], "Lumi's brain"), (config.DEFAULT_EMBED, "Lumi's memory")]
    tries = 0
    while True:
        try:
            names = ollama_tags()
            break
        except Exception:
            tries += 1
            msg = ("Waiting for Ollama to start..." if tries < 6 else
                   f"I can't find Ollama at {config.OLLAMA_URL}. Restart with the start script and choose a "
                   "local model, or use a remote GPU in Settings.")
            _set_state(state="offline" if tries >= 6 else "starting", message=msg, download=None)
            if not wait_forever:
                return
            time.sleep(3)
    try:
        pulled = False
        for model, label in want:
            if not ollama_has(model, ollama_tags()):
                _pull(model, f"{label} ({model})")
                pulled = True
        if pulled or STATE["state"] != "ready":
            _set_state(state="warming", message="Lumi is stretching...", download=None)
            try:                                   # load the model into memory so the first video isn't slow
                _client.post(config.OLLAMA_URL + "/v1/chat/completions", headers=headers(), timeout=300,
                             json={"model": s["local_model"], "max_tokens": 1, "stream": False,
                                   "messages": [{"role": "user", "content": "hi"}]})
            except Exception:
                pass
        _set_state(state="ready", message="Lumi is ready", download=None)
    except Exception as e:
        _set_state(state="error", message=str(e)[:300], download=None)


def ensure_local_models_async():
    global _ensure_thread
    if _ensure_thread is not None and _ensure_thread.is_alive():
        return
    if STATE["state"] != "ready":
        _set_state(state="starting", message="Lumi is waking up...", download=None)
    _ensure_thread = threading.Thread(target=ensure_local_models, daemon=True)
    _ensure_thread.start()


# ----------------------------------------------------------------------------------------
# Remote health / detection
# ----------------------------------------------------------------------------------------
_remote_cache = {"t": 0.0, "key": None, "val": None}


def remote_health(url: str, key: str = "", use_cache: bool = False) -> dict:
    """Understands the Lumi worker (/health) and plain OpenAI-compatible servers (/v1/models)."""
    ck = (url, key)
    if use_cache and _remote_cache["key"] == ck and time.time() - _remote_cache["t"] < 20:
        return _remote_cache["val"]
    out = {"ok": False, "kind": "", "llm": "", "embed": "", "asr": False, "gpu": "", "message": ""}
    if not url:
        out["message"] = "Paste the link first."
        return out
    try:
        r = _client.get(url + "/health", headers=headers(key), timeout=20)
        if r.status_code == 200 and "json" in r.headers.get("content-type", ""):
            d = r.json()
            if d.get("lumi_worker"):
                out.update(ok=True, kind="lumi-worker", llm=d.get("llm", ""), embed=d.get("embed", ""),
                           asr=bool(d.get("asr")), gpu=d.get("gpu", ""))
                if d.get("needs_key"):             # /health is open; check the key against a protected route
                    k = _client.get(url + "/v1/models", headers=headers(key), timeout=20)
                    if k.status_code in (401, 403):
                        out.update(ok=False, message="This server needs its password / API key. "
                                                     "Add it in the key field and connect again.")
                if out["message"]:
                    pass
                elif not d.get("ollama_up", True):
                    out.update(ok=False, message="The notebook is up but its model server is still "
                                                 "starting. Give it a minute and test again.")
                else:
                    out["message"] = "Connected"
        if not out["ok"] and not out["message"]:
            r = _client.get(url + "/v1/models", headers=headers(key), timeout=20)
            if r.status_code == 401 or r.status_code == 403:
                out["message"] = "The server asked for an API key. Add it below."
            elif r.status_code == 200:
                ids = [m.get("id", "") for m in (r.json().get("data") or [])]
                out.update(ok=True, kind="openai", llm=next((i for i in ids if i), ""), message="Connected")
            else:
                out["message"] = (f"The link answered, but not like a Lumi worker (HTTP {r.status_code}). "
                                  "Is it the right link?")
    except Exception as e:
        out["message"] = friendly_http_error(e, "that link")
    _remote_cache.update(t=time.time(), key=ck, val=out)
    return out


# ----------------------------------------------------------------------------------------
# The brain
# ----------------------------------------------------------------------------------------
class Brain:
    def __init__(self, settings: Optional[dict] = None):
        s = settings or config.load_settings()
        self.settings = s
        if s.get("mode") == "remote" and not s.get("remote_url"):
            raise BrainError("No remote GPU is connected yet. Open ⚙️ Settings → Remote GPU and paste the "
                             "link from the notebook (or restart with the start script and pick a local model).")
        self.remote = s.get("mode") == "remote" and bool(s.get("remote_url"))
        if self.remote:
            self.root = s["remote_url"]
            self.key = s.get("remote_key", "")
            h = remote_health(self.root, self.key, use_cache=True)
            if not h["ok"]:
                raise BrainError(h["message"] or "Can't reach the remote GPU.")
            self.model = s.get("remote_model") or h["llm"]
            self.embed_model = s.get("remote_embed_model") or h["embed"] or ""
            self.where = "your remote GPU"
        else:
            self.root = config.OLLAMA_URL
            self.key = ""
            self.model = s.get("local_model") or config.DEFAULT_MODEL
            self.embed_model = config.DEFAULT_EMBED
            self.where = "Ollama"
        if not self.model:
            raise BrainError("The remote server didn't say which model to use. Add its name in Settings.")
        self.base = self.root + "/v1"
        self.dialect = "egyptian" if s.get("answer_language") == "egyptian" else None
        self.cancel_check: Callable[[], None] = lambda: None

    # ---- raw calls --------------------------------------------------------------------
    def _payload(self, messages, max_tokens, temperature, stream, json_mode):
        p = {"model": self.model, "messages": messages, "max_tokens": max_tokens,
             "temperature": temperature, "top_p": 0.9, "stream": stream}
        if json_mode:
            p["response_format"] = {"type": "json_object"}
        return p

    def _raise_for(self, r: httpx.Response):
        if r.status_code < 400:
            return
        body = r.text[:400]
        if r.status_code == 404 and "model" in body.lower():
            raise BrainError(f"{self.where} doesn't have the model '{self.model}' yet. "
                             "If it was just installed, wait a minute for the download to finish.")
        if r.status_code in (401, 403):
            raise BrainError("The server rejected the API key.")
        if r.status_code in (502, 503, 504, 520, 521, 522, 523, 524) or "<html" in body.lower():
            raise BrainError(f"{self.where} didn't answer in time (HTTP {r.status_code}). If it is your Kaggle/Colab "
                             "notebook, check that it is still running, then try again.")
        raise BrainError(f"{self.where} answered HTTP {r.status_code}: {body}")

    def _raw(self, messages, max_tokens=700, temperature=0.3, json_mode=False) -> str:
        """Always streamed under the hood: bytes keep flowing, so tunnels (Cloudflare's 100 s limit) never time out."""
        self.cancel_check()
        last = None
        for attempt in range(3):
            try:
                try:
                    return "".join(self._raw_stream(messages, max_tokens, temperature, json_mode)).strip()
                except BadRequest:
                    if not json_mode:
                        raise
                    return "".join(self._raw_stream(messages, max_tokens, temperature, False)).strip()
            except Retryable as e:                       # gateway hiccup / model still loading: wait and retry
                last = e
                for _ in range(8):
                    self.cancel_check()
                    time.sleep(1)
            except BadRequest as e:
                raise BrainError(str(e)) from e
        raise BrainError(str(last))

    def _raw_stream(self, messages, max_tokens, temperature, json_mode=False) -> Iterator[str]:
        try:
            with _client.stream("POST", self.base + "/chat/completions", headers=headers(self.key),
                                json=self._payload(messages, max_tokens, temperature, True, json_mode)) as r:
                if r.status_code >= 400:
                    r.read()
                    if r.status_code == 400 and json_mode:
                        raise BadRequest(r.text[:300])
                    if r.status_code in (502, 503, 504, 520, 521, 522, 523, 524):
                        raise Retryable(f"{self.where} didn't answer in time (HTTP {r.status_code}). If it is your "
                                        "Kaggle/Colab notebook, check that it is still running, then try again.")
                    self._raise_for(r)
                for line in r.iter_lines():
                    self.cancel_check()
                    if not line or not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk == "[DONE]":
                        return
                    try:
                        d = json.loads(chunk)
                    except Exception:
                        continue
                    if isinstance(d, dict) and d.get("error"):
                        raise BrainError(f"{self.where} reported a problem: {str(d['error'])[:200]}")
                    try:
                        piece = (d["choices"][0].get("delta") or {}).get("content")
                    except Exception:
                        continue
                    if piece:
                        yield piece
        except (BrainError, BadRequest, Retryable):
            raise
        except httpx.HTTPError as e:
            raise BrainError(friendly_http_error(e, self.where)) from e

    # ---- guarded calls ----------------------------------------------------------------
    def _with_strict(self, messages, lang):
        msgs = [dict(m) for m in messages]
        for m in reversed(msgs):
            if m["role"] == "user":
                m["content"] = m["content"] + "\n\n" + lg.strict_followup(lang, self.dialect)
                break
        return msgs

    def _translate(self, bad: str, lang: str, max_tokens: int) -> str:
        name = lg.lang_name(lang)
        return self._raw(
            [{"role": "system", "content": "You are a careful translator and editor."},
             {"role": "user", "content": f"Rewrite the text below entirely in {name}. Translate any Chinese, "
                                         f"Japanese or Korean parts into {name}. Keep the meaning, the "
                                         f"formatting and any [S1]-style citations. Output only the "
                                         f"rewritten text.\n\n{bad}"}],
            max_tokens=max_tokens, temperature=0.0)

    def text(self, messages, lang: Optional[str], max_tokens=700, temperature=0.3) -> str:
        out = self._raw(messages, max_tokens, temperature)
        if lg.lang_ok(out, lang):
            return out
        out2 = self._raw(self._with_strict(messages, lang), max_tokens, 0.0)
        if lg.lang_ok(out2, lang):
            return out2
        try:
            out3 = self._translate(out2 or out, lang, max_tokens)
            if lg.lang_ok(out3, lang):
                return out3
            out2 = out3 or out2
        except BrainError:
            pass
        return lg.strip_cjk(out2 or out)

    def json(self, messages, lang: Optional[str], max_tokens=500, temperature=0.2,
             validate: Optional[Callable[[object], bool]] = None):
        """JSON object whose string values are guaranteed (as far as we can tell) clean."""
        last_obj = None
        for attempt in range(3):
            msgs = messages if attempt == 0 else self._with_strict(messages, lang)
            raw = self._raw(msgs, max_tokens, temperature if attempt == 0 else 0.0, json_mode=True)
            obj = parse_json(raw)
            if obj is None or (validate and not validate(obj)):
                continue
            last_obj = obj
            if lg.json_ok(obj, lang):
                return obj
        if last_obj is not None:
            return lg.map_strings(last_obj, lg.strip_cjk)
        return None

    def _stream_pieces(self, messages, max_tokens, temperature) -> Iterator[str]:
        try:
            yield from self._raw_stream(messages, max_tokens, temperature)
        except Retryable as e:
            raise BrainError(str(e)) from e

    def stream(self, messages, lang: Optional[str], max_tokens=700, temperature=0.3) -> Iterator[dict]:
        """Yields {"t":"token","v":str} and, if the model drifts, {"t":"reset"} followed by a clean answer."""
        allow = (lang or "").split("-")[0].lower() in lg.CJK_LANGS
        acc, bad = [], False
        for piece in self._stream_pieces(messages, max_tokens, temperature):
            if not allow and lg.has_cjk(piece):
                bad = True
                break
            acc.append(piece)
            yield {"t": "token", "v": piece}
        full = "".join(acc)
        if not bad and not lg.lang_ok(full, lang):
            bad = True
        if bad:
            yield {"t": "reset"}
            msgs = self._with_strict(messages, lang)
            clean = self._raw(msgs, max_tokens, 0.0)
            if not lg.lang_ok(clean, lang):
                try:
                    clean = self._translate(clean or full, lang, max_tokens)
                except BrainError:
                    pass
            clean = clean if lg.lang_ok(clean, lang) else lg.strip_cjk(clean or full)
            for chunk in word_chunks(clean):
                yield {"t": "token", "v": chunk}
                time.sleep(0.012)

    # ---- embeddings -------------------------------------------------------------------
    def embed(self, texts: List[str], batch: int = 16) -> Optional[np.ndarray]:
        """Unit-length vectors, or None when embeddings are unavailable (callers fall back to BM25)."""
        if not texts or not self.embed_model:
            return None
        vecs = []
        try:
            for i in range(0, len(texts), batch):
                self.cancel_check()
                chunk = [t[:1200] for t in texts[i:i + batch]]
                r = _client.post(self.base + "/embeddings", headers=headers(self.key), timeout=600,
                                 json={"model": self.embed_model, "input": chunk})
                if r.status_code >= 400:
                    return None
                data = sorted(r.json()["data"], key=lambda d: d.get("index", 0))
                vecs.extend(d["embedding"] for d in data)
            arr = np.asarray(vecs, dtype=np.float32)
            if arr.shape[0] != len(texts):
                return None
            arr /= (np.linalg.norm(arr, axis=1, keepdims=True) + 1e-9)
            return arr
        except Cancelled:
            raise
        except Exception:
            return None
