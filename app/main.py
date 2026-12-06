"""main.py - Lumi's web server (API + the single-page UI)."""
import json
import re
import shutil
import threading
import time
import traceback
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import config, pipeline, rag, store
from .llm import (STATE, Brain, BrainError, Cancelled, ensure_local_models_async, ollama_tags, remote_health)
from .transcript import fmt

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app):
    for p in config.TMP_DIR.glob("*"):                       # leftovers from a previous run
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    cur = config.apply_env_overrides()
    if cur["mode"] == "local":
        ensure_local_models_async()
    elif cur["remote_url"]:                                   # learn whether the remote worker can also listen
        def probe():
            h = remote_health(cur["remote_url"], cur["remote_key"])
            config.save_settings({"remote_asr": bool(h["ok"] and h["asr"])})
        threading.Thread(target=probe, daemon=True).start()
    yield


app = FastAPI(title="Lumi", version=config.VERSION, lifespan=lifespan)


# ----------------------------------------------------------------------------------------
# status + settings
# ----------------------------------------------------------------------------------------
@app.get("/api/health")
def health():
    return {"ok": True, "version": config.VERSION}


def current_status() -> dict:
    s = config.load_settings()
    busy = any(j["status"] in ("queued", "running") for j in JOBS.values())
    base = {"version": config.VERSION, "mode": s["mode"], "busy": busy}
    if s["mode"] == "remote" and not s["remote_url"]:
        return {**base, "state": "needs_link", "message": "Paste your remote GPU link to get started.",
                "download": None, "model": "", "gpu": "", "asr": False}
    if s["mode"] == "remote" and s["remote_url"]:
        h = remote_health(s["remote_url"], s["remote_key"], use_cache=True)
        return {**base, "state": "ready" if h["ok"] else "offline",
                "message": "Connected to your remote GPU" if h["ok"] else h["message"],
                "download": None, "model": h["llm"], "gpu": h["gpu"], "asr": h["asr"]}
    return {**base, "state": STATE["state"], "message": STATE["message"], "download": STATE["download"],
            "model": s["local_model"], "gpu": "", "asr": False}


@app.get("/api/status")
def status():
    return current_status()


@app.get("/api/settings")
def get_settings():
    return {"settings": config.public_settings(), "defaults": {k: v for k, v in config.DEFAULT_SETTINGS.items()
                                                                if k not in ("remote_key",)}}


@app.put("/api/settings")
async def put_settings(request: Request):
    patch = await request.json()
    before = config.load_settings()
    if patch.get("remote_key") is None:                      # UI never gets the key back; keep it
        patch.pop("remote_key", None)
    s = config.save_settings(patch)
    health_info = None
    if s["mode"] == "remote":
        health_info = remote_health(s["remote_url"], s["remote_key"])
        s = config.save_settings({"remote_asr": bool(health_info["ok"] and health_info["asr"])})
    elif before["mode"] != "local" or before["local_model"] != s["local_model"]:
        ensure_local_models_async()
    return {"settings": config.public_settings(), "health": health_info}


@app.post("/api/settings/test")
async def test_remote(request: Request):
    body = await request.json()
    url = config.normalize_url(body.get("remote_url", ""))
    key = body.get("remote_key")
    if key is None:                                           # reuse the saved key when the field is left blank
        key = config.load_settings().get("remote_key", "")
    return {"url": url, **remote_health(url, key)}


@app.post("/api/settings/reset")
def reset_settings():
    config.reset_settings()
    ensure_local_models_async()
    return {"settings": config.public_settings()}


# ----------------------------------------------------------------------------------------
# jobs
# ----------------------------------------------------------------------------------------
JOBS: dict = {}
JOBS_LOCK = threading.Lock()
RUN_LOCK = threading.Lock()               # one video at a time keeps small machines happy


def _public_job(j: dict) -> dict:
    return {k: j.get(k) for k in ("id", "status", "stage", "progress", "message", "video_id", "error",
                                  "details", "name", "queued_behind")}


def _run(job: dict, src: dict, language: str):
    cancel_ev: threading.Event = job["_cancel"]

    def cancel():
        if cancel_ev.is_set():
            raise Cancelled()

    def P(stage, pct, msg):
        job.update(stage=stage, progress=round(float(pct), 1), message=msg)

    try:
        job.update(status="queued", message="Waiting for my turn...")
        while not RUN_LOCK.acquire(timeout=0.5):
            cancel()
        try:
            job.update(status="running")
            settings = config.load_settings()
            rec = pipeline.run_job(src, language, settings, P, cancel)
            job.update(status="done", stage="done", progress=100, message="Done!", video_id=rec["id"])
        finally:
            RUN_LOCK.release()
    except Cancelled:
        job.update(status="cancelled", message="Cancelled.")
    except BrainError as e:
        job.update(status="error", error=str(e), details="")
    except Exception as e:                                     # a bug - say so, but stay friendly
        job.update(status="error", error="Something unexpected happened. Try again, and if it repeats, "
                                          "the details below will help.",
                   details=f"{type(e).__name__}: {e}\n{traceback.format_exc()[-1500:]}")
        print(traceback.format_exc(), flush=True)
    finally:
        p = src.get("path")
        if p and src["kind"] in ("media", "subs"):
            Path(p).unlink(missing_ok=True)


@app.post("/api/jobs")
async def create_job(kind: str = Form(...), language: str = Form("auto"), url: str = Form(""),
                     file: UploadFile = File(None)):
    job_id = store.new_id()
    config.ensure_dirs()
    if kind == "youtube":
        u = url.strip()
        if not re.match(r"^(https?://)?([\w-]+\.)?(youtube\.com|youtu\.be|youtube-nocookie\.com)/", u, re.I):
            raise HTTPException(400, "That doesn't look like a YouTube link.")
        if not u.startswith("http"):
            u = "https://" + u
        src, name = {"kind": "youtube", "url": u}, u
    elif kind in ("media", "subs"):
        if file is None or not file.filename:
            raise HTTPException(400, "Please choose a file first.")
        safe = re.sub(r"[^\w.\- ]+", "_", Path(file.filename).name)[:100] or "upload"
        dest = config.TMP_DIR / f"{job_id}_{safe}"
        size = 0
        with open(dest, "wb") as f:
            while chunk := await file.read(1 << 20):
                f.write(chunk)
                size += len(chunk)
        if size == 0:
            dest.unlink(missing_ok=True)
            raise HTTPException(400, "That file is empty.")
        src, name = {"kind": kind, "path": str(dest), "name": file.filename}, file.filename
    else:
        raise HTTPException(400, "Unknown input type.")
    job = {"id": job_id, "status": "queued", "stage": "fetch", "progress": 0, "message": "Starting...",
           "name": name, "_cancel": threading.Event()}
    with JOBS_LOCK:
        JOBS[job_id] = job
        for old in [k for k, v in JOBS.items() if v["status"] in ("done", "error", "cancelled")
                    and k != job_id][:-20]:
            JOBS.pop(old, None)
    threading.Thread(target=_run, args=(job, src, language), daemon=True).start()
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Unknown job")
    return _public_job(job)


@app.post("/api/jobs/{job_id}/cancel")
def job_cancel(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Unknown job")
    job["_cancel"].set()
    return {"ok": True}


# ----------------------------------------------------------------------------------------
# videos
# ----------------------------------------------------------------------------------------
@app.get("/api/videos")
def videos():
    return {"videos": store.list_cards()}


def _need(vid: str) -> dict:
    rec = store.load(vid)
    if not rec:
        raise HTTPException(404, "I can't find that video on the shelf.")
    return rec


@app.get("/api/videos/{vid}")
def video(vid: str):
    rec = _need(vid)
    rec.pop("blocks", None)
    return rec


@app.delete("/api/videos/{vid}")
def delete_video(vid: str):
    _need(vid)
    rag.forget(vid)
    store.delete(vid)
    return {"ok": True}


@app.post("/api/videos/{vid}/chat/clear")
def clear_chat(vid: str):
    rec = _need(vid)
    rec["chat"] = []
    store.save(rec)
    return {"ok": True}


def sse(gen):
    def wrap():
        try:
            for ev in gen:
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except BrainError as e:
            yield f"data: {json.dumps({'t': 'error', 'v': str(e)}, ensure_ascii=False)}\n\n"
        except Exception as e:
            print(traceback.format_exc(), flush=True)
            yield f"data: {json.dumps({'t': 'error', 'v': 'Something unexpected happened: ' + str(e)[:200]}, ensure_ascii=False)}\n\n"
    return StreamingResponse(wrap(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _ready_brain():
    settings = config.load_settings()
    brain = Brain(settings)
    if not brain.remote and STATE["state"] != "ready":
        raise BrainError("Lumi is still waking up" + (f" ({STATE['download']['pct']:.0f}% downloaded)"
                                                      if STATE.get("download") else "") + ". Try again in a moment!")
    return settings, brain


@app.post("/api/videos/{vid}/ask")
async def ask(vid: str, request: Request):
    body = await request.json()
    question = str(body.get("question") or "").strip()[:2000]
    if not question:
        raise HTTPException(400, "Type a question first.")
    rec = _need(vid)

    def gen():
        settings, brain = _ready_brain()
        for ev in rag.ask_stream(rec, question, settings, brain):
            if ev["t"] == "done":
                fresh = store.load(vid) or rec
                fresh.setdefault("chat", []).append(
                    {"q": question, "a": ev["answer"], "t": time.time(),
                     "sources": [{k: s[k] for k in ("id", "start", "end", "header", "text", "part_id")}
                                 for s in ev.pop("src_data")]})
                fresh["chat"] = fresh["chat"][-60:]
                store.save(fresh)
            yield ev
    return sse(gen())


@app.post("/api/videos/{vid}/explain")
async def explain(vid: str, request: Request):
    body = await request.json()
    target = str(body.get("id") or "")
    rec = _need(vid)
    if not re.fullmatch(r"\d+(\.\d+)?", target):
        raise HTTPException(400, "Bad part id.")
    cached = rec.get("explanations", {}).get(target)

    def gen():
        if cached and not body.get("refresh"):
            yield {"t": "done", "answer": cached, "cached": True}
            return
        settings, brain = _ready_brain()
        for ev in rag.explain_stream(rec, target, settings, brain):
            if ev["t"] == "done":
                fresh = store.load(vid) or rec
                fresh.setdefault("explanations", {})[target] = ev["answer"]
                store.save(fresh)
            yield ev
    return sse(gen())


@app.get("/api/videos/{vid}/export.md")
def export_md(vid: str):
    r = _need(vid)
    L = [f"# {r['emoji']} {r['title']}", "", f"*{r['language']} · {fmt(r['duration'])} · made with Lumi*", "",
         "## TL;DR", "", r["tldr"], "", "## Key takeaways", ""]
    L += [f"- {t}" for t in r["takeaways"]] + ["", "## Details", "", r["summary_detailed"], "", "## Chapters", ""]
    for c in r["chapters"]:
        L += [f"### {c['id']}. {c['title']}  `{fmt(c['start'])} - {fmt(c['end'])}`", "", c["summary"], ""]
        for p in c["parts"]:
            L += [f"- **{p['id']} {p['title']}** `{fmt(p['start'])}`: {p['summary']}"]
            if p["id"] in r.get("explanations", {}):
                L += ["", "  > " + r["explanations"][p["id"]].replace("\n", "\n  > "), ""]
        L.append("")
    return PlainTextResponse("\n".join(L), headers={"Content-Disposition": 'attachment; filename="lumi-summary.md"'},
                             media_type="text/markdown; charset=utf-8")


# ----------------------------------------------------------------------------------------
# the UI
# ----------------------------------------------------------------------------------------
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")
