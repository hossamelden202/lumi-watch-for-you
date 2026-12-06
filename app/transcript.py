"""
transcript.py - get timed text out of a YouTube link, a media file or a subtitle file.

  subtitles (.srt/.vtt/.txt)  -> parsed directly (fast, no AI needed)
  media file                  -> ffmpeg -> faster-whisper (local)  OR  the remote GPU worker
  YouTube link                -> captions via yt-dlp, or audio -> ASR (Arabic prefers real ASR)
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

import httpx

from . import config, langguard as lg
from .llm import Cancelled, BrainError, headers, _client

SR = 16000
Progress = Callable[[float, str], None]


@dataclass
class Snip:
    text: str
    start: float
    end: float


def clean(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").replace("\n", " ")).strip()


def is_noise(t: str) -> bool:
    return (not t) or bool(re.fullmatch(r"[\[\(][^\]\)]*[\]\)]", t))     # [Music] (Applause)


def looping(t: str) -> bool:
    w = t.split()
    return len(w) > 12 and len(set(w)) / len(w) < 0.3


def guess_language(text: str) -> str:
    s = lg.script_stats(text[:20000])
    if s["cjk"] > max(s["ar"], s["latin"]):
        return "zh"
    if s["ar"] > s["latin"]:
        return "ar"
    return "en"


def norm_lang(l) -> Optional[str]:
    if not l:
        return None
    l = str(l).strip().lower()
    if l in ("", "auto", "auto-detect"):
        return None
    return {"arabic": "ar", "english": "en"}.get(l, l.replace("_", "-").split("-")[0])


# ----------------------------------------------------------------------------------------
# subtitle files
# ----------------------------------------------------------------------------------------
_TS = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")


def _sec(h, m, s, ms) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000.0


def parse_subtitles(raw: bytes, filename: str = "") -> (List[Snip], bool):
    """Returns (snips, timed). Handles .srt, .vtt and plain text (no timings)."""
    for enc in ("utf-8-sig", "utf-16", "cp1256", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except Exception:
            continue
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    snips: List[Snip] = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        m = _TS.search(lines[i])
        if m:
            a = _sec(*m.group(1, 2, 3, 4))
            b = _sec(*m.group(5, 6, 7, 8))
            i += 1
            buf = []
            while i < len(lines) and lines[i].strip():
                buf.append(lines[i])
                i += 1
            t = clean(re.sub(r"<[^>]+>|\{\\[^}]*\}", "", " ".join(buf)))
            if not is_noise(t) and not (snips and snips[-1].text == t):
                snips.append(Snip(t, a, max(b, a)))
        else:
            i += 1
    if snips:
        return snips, True
    # plain text: sentences with synthetic timing so the rest of the pipeline works
    body = clean(re.sub(r"\n{2,}", " . ", text))
    sentences = [s.strip() for s in re.split(r"(?<=[.!?؟。])\s+", body) if s.strip(" .")]
    t = 0.0
    for s in sentences:
        d = max(2.0, len(s) / 14.0)
        snips.append(Snip(s, t, t + d))
        t += d
    return snips, False


# ----------------------------------------------------------------------------------------
# ffmpeg
# ----------------------------------------------------------------------------------------
def _ffmpeg(args: List[str], cancel: Callable[[], None]):
    p = subprocess.Popen(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", *args],
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    while p.poll() is None:
        try:
            cancel()
        except Cancelled:
            p.kill()
            raise
        time.sleep(0.3)
    if p.returncode != 0:
        err = (p.stderr.read() or b"").decode("utf-8", "replace").strip()
        err = err if len(err) < 400 else err[:200] + " ... " + err[-200:]
        raise BrainError("I couldn't read that audio/video file (is it damaged?). " + err)


def has_audio(path: str) -> Optional[bool]:
    """True/False if ffprobe can tell, None if it can't (then just try)."""
    try:
        p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                            "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60)
        if p.returncode != 0:
            return None
        return bool(p.stdout.strip())
    except Exception:
        return None


def to_wav(src: str, dst: str, max_seconds: Optional[float], cancel) -> str:
    if has_audio(src) is False:
        raise BrainError("That file has no sound track (it looks like a video without audio). "
                         "Download the video again with its audio, or upload the subtitles instead.")
    args = ["-i", src, "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(SR)]
    if max_seconds:
        args += ["-t", str(int(max_seconds))]
    _ffmpeg(args + ["-f", "wav", dst], cancel)
    if not os.path.exists(dst) or os.path.getsize(dst) < 2000:
        raise BrainError("That file has no audio I can listen to.")
    return dst


def to_ogg(src: str, dst: str, max_seconds: Optional[float], cancel) -> str:
    if has_audio(src) is False:
        raise BrainError("That file has no sound track (it looks like a video without audio). "
                         "Download the video again with its audio, or upload the subtitles instead.")
    args = ["-i", src, "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(SR)]
    if max_seconds:
        args += ["-t", str(int(max_seconds))]
    try:
        _ffmpeg(args + ["-c:a", "libopus", "-b:a", "24k", "-f", "ogg", dst], cancel)
    except BrainError:
        _ffmpeg(args + ["-c:a", "flac", "-f", "flac", dst], cancel)       # no opus encoder? flac always works
    if not os.path.exists(dst) or os.path.getsize(dst) < 500:
        raise BrainError("That file has no audio I can listen to.")
    return dst


def probe_duration(path: str) -> float:
    try:
        p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                            "default=noprint_wrappers=1:nokey=1", str(path)],
                           capture_output=True, text=True, timeout=30)
        return float((p.stdout or "0").strip() or 0)
    except Exception:
        return 0.0


# ----------------------------------------------------------------------------------------
# local ASR (faster-whisper)
# ----------------------------------------------------------------------------------------
_whisper = {"model": None, "name": ""}
_whisper_lock = threading.Lock()


def whisper_plan():
    if config.WHISPER_MODEL:
        name = config.WHISPER_MODEL
    else:
        name = None
    cuda = False
    try:
        import ctranslate2
        cuda = ctranslate2.get_cuda_device_count() > 0
    except Exception:
        pass
    if cuda:
        return name or "large-v3-turbo", "cuda", "float16"
    return name or "small", "cpu", "int8"


def load_whisper(P: Progress):
    with _whisper_lock:
        if _whisper["model"] is None:
            from faster_whisper import WhisperModel
            name, device, ctype = whisper_plan()
            P(0.02, f"Getting Lumi's ears ready ({name}, first time only)...")
            try:
                m = WhisperModel(name, device=device, compute_type=ctype,
                                 cpu_threads=min(8, os.cpu_count() or 4), download_root=config.WHISPER_DIR)
            except Exception as e:
                raise BrainError("Lumi couldn't load her speech model. The first run needs internet "
                                 f"to download it ({name}). Details: {str(e)[:200]}") from e
            _whisper.update(model=m, name=f"{name} on {device}")
        return _whisper["model"], _whisper["name"]


def transcribe_local(wav: str, language: Optional[str], duration: float, P: Progress, cancel) -> (List[Snip], str, str):
    model, label = load_whisper(P)
    cpu = "cpu" in label
    segs, info = model.transcribe(
        wav, language=language, beam_size=1 if cpu else 5, vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500}, condition_on_previous_text=False,
        no_speech_threshold=0.6, log_prob_threshold=-1.0)
    lang = info.language or language or "en"
    total = max(duration or info.duration or 1.0, 1.0)
    allow = lang in lg.CJK_LANGS
    out: List[Snip] = []
    last = None
    for s in segs:
        cancel()
        t = clean(s.text)
        ok = t and t != last and not looping(t) and (allow or not lg.has_cjk(t)) and not is_noise(t)
        if ok:
            out.append(Snip(t, float(s.start), float(s.end)))
        last = t
        P(min(s.end / total, 1.0), f"Listening... {fmt(s.end)} of {fmt(total)}")
    if not out:
        raise BrainError("I couldn't hear any speech in that file.")
    return out, lang, f"AI listening (whisper {label})"


def fmt(sec: float) -> str:
    s = int(sec)
    h, m, x = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}:{m:02d}:{x:02d}" if h else f"{m:02d}:{x:02d}"


# ----------------------------------------------------------------------------------------
# remote ASR (the Lumi worker notebook)
# ----------------------------------------------------------------------------------------
def transcribe_remote(ogg: str, language: Optional[str], url: str, key: str, P: Progress, cancel) -> (List[Snip], str, str):
    P(0.02, "Sending the audio to your remote GPU...")
    with open(ogg, "rb") as f:
        h = headers(key)
        h.pop("Content-Type", None)
        r = _client.post(url + "/asr/start", headers=h, timeout=600,
                         files={"file": (os.path.basename(ogg), f, "audio/ogg")},
                         data={"language": language or ""})
    if r.status_code >= 400:
        raise BrainError(f"The remote GPU refused the audio (HTTP {r.status_code}): {r.text[:200]}")
    job = r.json()["job_id"]
    fails = 0
    while True:
        cancel()
        time.sleep(2)
        try:
            d = _client.get(f"{url}/asr/{job}", headers=headers(key), timeout=30).json()
            fails = 0
        except Exception as e:
            fails += 1
            if fails > 10:
                raise BrainError("Lost the connection to the remote GPU while it was listening.") from e
            continue
        if d.get("status") == "error":
            raise BrainError("The remote GPU couldn't transcribe it: " + str(d.get("error"))[:300])
        P(float(d.get("progress") or 0), d.get("message") or "Listening on the remote GPU...")
        if d.get("status") == "done":
            lang = d.get("language") or language or "en"
            allow = lang in lg.CJK_LANGS
            snips, last = [], None
            for s in d.get("segments", []):
                t = clean(s.get("text", ""))
                if t and t != last and not looping(t) and (allow or not lg.has_cjk(t)) and not is_noise(t):
                    snips.append(Snip(t, float(s["start"]), float(s["end"])))
                last = t
            if not snips:
                raise BrainError("I couldn't hear any speech in that file.")
            return snips, lang, "AI listening (remote GPU)"


# ----------------------------------------------------------------------------------------
# YouTube
# ----------------------------------------------------------------------------------------
def _ydl_opts(**extra):
    o = {"quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": 30,
         "retries": 10, "fragment_retries": 10, "extractor_retries": 3,
         "http_chunk_size": 10 * 1024 * 1024}      # chunked download avoids YouTube's throttling / broken pipes
    if config.COOKIES_PATH.is_file():
        o["cookiefile"] = str(config.COOKIES_PATH)
    o.update(extra)
    return o


def yt_info(url: str) -> dict:
    import yt_dlp
    try:
        with yt_dlp.YoutubeDL(_ydl_opts(skip_download=True)) as y:
            return y.extract_info(url, download=False)
    except Exception as e:
        raise BrainError(_yt_error(e)) from e


def _yt_error(e: Exception) -> str:
    m = str(e)
    if "Sign in" in m or "bot" in m.lower():
        return ("YouTube wants a sign-in for this video. Put a cookies.txt file in Lumi's data folder, "
                "or upload the audio/video file instead.")
    if "Private" in m or "private" in m:
        return "That video is private."
    if "unavailable" in m.lower():
        return "That video isn't available."
    if "Unable to download" in m or "urlopen" in m or "Temporary failure" in m:
        return "I couldn't reach YouTube. Check your internet connection."
    return "I couldn't open that YouTube link: " + re.sub(r"\x1b\[[0-9;]*m", "", m)[:250]


def yt_captions(info: dict, prefer: Optional[str]) -> (List[Snip], str):
    manual = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    vid_lang = info.get("language")

    def pick(d, is_auto):
        if not d:
            return None
        keys = list(d.keys())
        if prefer:
            for k in keys:
                if k.startswith(prefer):
                    return k
            if is_auto:
                return None
        if is_auto:
            for k in keys:
                if k.endswith("-orig"):
                    return k
            if vid_lang and vid_lang in d:
                return vid_lang
            return "en" if "en" in d else keys[0]
        return vid_lang if vid_lang in d else keys[0]

    key = pool = None
    for d, is_auto in ((manual, False), (auto, True)):
        key = pick(d, is_auto)
        if key:
            pool = d
            break
    if not key:
        raise BrainError("No captions found.")
    fmt_ = next((f for f in pool[key] if f.get("ext") == "json3"), None)
    if not fmt_:
        raise BrainError("No usable caption format.")
    r = _client.get(fmt_["url"], timeout=30)
    r.raise_for_status()
    snips = []
    for ev in r.json().get("events", []):
        segs = ev.get("segs")
        if not segs:
            continue
        t = clean("".join(s.get("utf8", "") for s in segs))
        if is_noise(t):
            continue
        st = ev.get("tStartMs", 0) / 1000
        snips.append(Snip(t, st, st + ev.get("dDurationMs", 0) / 1000))
    if not snips:
        raise BrainError("Captions were empty.")
    return snips, key.replace("-orig", "").split("-")[0]


def yt_download_audio(url: str, outdir: str, cancel) -> str:
    import yt_dlp

    was_cancelled = []

    def hook(_):
        try:
            cancel()
        except Cancelled:
            was_cancelled.append(True)
            raise

    try:
        with yt_dlp.YoutubeDL(_ydl_opts(format="bestaudio/best", outtmpl=os.path.join(outdir, "src.%(ext)s"),
                                        progress_hooks=[hook])) as y:
            y.download([url])
    except Exception as e:
        if was_cancelled:
            raise Cancelled()
        raise BrainError(_yt_error(e)) from e
    files = [p for p in Path(outdir).glob("src.*") if p.stat().st_size > 0]
    if not files:
        raise BrainError("YouTube gave me no audio for that video.")
    return str(max(files, key=lambda p: p.stat().st_size))


# ----------------------------------------------------------------------------------------
# the one entry point
# ----------------------------------------------------------------------------------------
def acquire(src: dict, language: str, max_minutes: int, settings: dict, P: Progress, cancel) -> dict:
    """
    src: {"kind":"subs","path"} | {"kind":"media","path","name"} | {"kind":"youtube","url"}
    Returns {"snips","language","source","title","duration","timed"}
    """
    lang = norm_lang(language)
    max_s = max_minutes * 60 if max_minutes else None
    remote_asr = settings.get("mode") == "remote" and settings.get("remote_url") and settings.get("remote_asr")
    config.ensure_dirs()
    work = tempfile.mkdtemp(prefix="job_", dir=str(config.TMP_DIR))
    try:
        kind = src["kind"]

        def asr(path: str, duration: float):
            if remote_asr:
                ogg = to_ogg(path, os.path.join(work, "a.ogg"), max_s, cancel)
                return transcribe_remote(ogg, lang, settings["remote_url"], settings.get("remote_key", ""),
                                         P, cancel)
            wav = to_wav(path, os.path.join(work, "a.wav"), max_s, cancel)
            return transcribe_local(wav, lang, min(duration, max_s) if max_s else duration, P, cancel)

        if kind == "subs":
            P(0.5, "Reading the subtitles...")
            raw = Path(src["path"]).read_bytes()
            snips, timed = parse_subtitles(raw, src.get("name", ""))
            if not snips:
                raise BrainError("I couldn't find any text in that subtitle file.")
            if max_s:
                snips = [s for s in snips if s.start < max_s]
            text = " ".join(s.text for s in snips[:400])
            return dict(snips=snips, language=lang or guess_language(text), source="subtitles file",
                        title=Path(src.get("name") or "subtitles").stem, duration=snips[-1].end, timed=timed)

        if kind == "media":
            dur = probe_duration(src["path"])
            snips, l, label = asr(src["path"], dur)
            return dict(snips=snips, language=l, source=label, title=Path(src.get("name") or "media").stem,
                        duration=dur or snips[-1].end, timed=True)

        if kind == "youtube":
            P(0.05, "Opening the YouTube link...")
            info = yt_info(src["url"])
            title = info.get("title") or "YouTube video"
            dur = float(info.get("duration") or 0)
            vid_lang = (info.get("language") or "").split("-")[0] or None
            want_ar = (lang or vid_lang) == "ar"

            def via_captions():
                P(0.15, "Fetching YouTube captions...")
                sn, l = yt_captions(info, lang)
                if max_s:
                    sn = [s for s in sn if s.start < max_s]
                if not sn:
                    raise BrainError("Captions were empty.")
                return sn, l, "YouTube captions"

            def via_audio():
                P(0.1, "Downloading the audio...")
                audio = yt_download_audio(src["url"], work, cancel)
                return asr(audio, dur)

            order = [via_audio, via_captions] if want_ar else [via_captions, via_audio]
            errors = []
            for fn in order:
                try:
                    snips, l, label = fn()
                    return dict(snips=snips, language=l, source=label, title=title,
                                duration=dur or snips[-1].end, timed=True)
                except Cancelled:
                    raise
                except Exception as e:
                    errors.append(re.sub(r"https?://\S+", "<link>", str(e))[:260])
            blob = " ".join(errors)
            if "429" in blob or "Too Many" in blob or "Broken pipe" in blob or "Sign in" in blob:
                raise BrainError("YouTube is blocking or rate-limiting this computer right now, so I couldn't get the "
                                 "video. Easiest fix: download the video and drop the file here. Or put a cookies.txt "
                                 "in the data folder, or wait a while and retry. (Details: " + blob[:240] + ")")
            raise BrainError("I couldn't get the words from that video. " + " | ".join(errors) +
                             " Tip: download the audio and upload it instead.")
        raise BrainError("Unknown input type.")
    finally:
        shutil.rmtree(work, ignore_errors=True)
