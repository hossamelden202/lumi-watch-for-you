"""
Lumi remote worker - runs on a Kaggle / Colab / cloud GPU and exposes ONE port:

    GET  /health            what's running (Lumi's "Connect" button reads this)
    *    /v1/...  /api/...  forwarded to the local Ollama (chat, streaming, embeddings)
    POST /asr/start         upload audio -> job id         (faster-whisper on the GPU)
    GET  /asr/{job}         progress, then the timed segments

ASR is a polling job on purpose: free tunnels cut requests that stay silent for ~100 s.
Environment: LUMI_LLM, LUMI_EMBED, OLLAMA_URL, LUMI_KEY (optional shared password), WHISPER_MODEL.
"""
import asyncio
import json
import os
import subprocess
import tempfile
import threading
import time
import uuid

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse

OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
LLM = os.environ.get("LUMI_LLM", "qwen2.5:7b")
EMBED = os.environ.get("LUMI_EMBED", "bge-m3")
KEY = os.environ.get("LUMI_KEY", "")
FAKE_ASR = os.environ.get("LUMI_FAKE_ASR") == "1"        # only used by Lumi's own tests

app = FastAPI(title="Lumi worker")


@app.middleware("http")
async def check_key(request: Request, call_next):
    if KEY and request.url.path != "/health":
        if request.headers.get("authorization", "") != f"Bearer {KEY}":
            return JSONResponse({"detail": "Wrong or missing key."}, status_code=401)
    return await call_next(request)


# ----------------------------------------------------------------------------- health
def gpu_name() -> str:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=5).stdout.strip().splitlines()
        return " + ".join(dict.fromkeys(x.strip() for x in out if x.strip()))
    except Exception:
        return ""


def asr_available() -> bool:
    if FAKE_ASR:
        return True
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


@app.get("/health")
async def health():
    up = False
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            up = (await c.get(OLLAMA + "/api/tags")).status_code == 200
    except Exception:
        pass
    return {"lumi_worker": True, "ollama_up": up, "llm": LLM, "embed": EMBED, "asr": asr_available(),
            "gpu": gpu_name() or "CPU only", "needs_key": bool(KEY)}


# ----------------------------------------------------------------------------- proxy to Ollama
async def forward(request: Request, path: str):
    body = await request.body()
    try:
        wants_stream = bool(json.loads(body or b"{}").get("stream"))
    except Exception:
        wants_stream = False
    client = httpx.AsyncClient(timeout=httpx.Timeout(connect=10, read=900, write=60, pool=10))
    req = client.build_request(request.method, f"{OLLAMA}/{path}", content=body,
                               headers={"content-type": request.headers.get("content-type", "application/json")})

    if wants_stream:
        # Answer headers immediately and send SSE comments while the model loads / reads a long prompt,
        # so tunnels (Cloudflare drops silent connections after ~100 s) never time out.
        async def gen_stream():
            task = asyncio.ensure_future(client.send(req, stream=True))
            try:
                while not task.done():
                    await asyncio.wait({task}, timeout=10)
                    if not task.done():
                        yield b": keepalive\n\n"
                try:
                    r = task.result()
                except httpx.HTTPError as e:
                    yield ("data: " + json.dumps({"error": f"The model server isn't answering yet: {type(e).__name__}"}) + "\n\n").encode()
                    return
                try:
                    if r.status_code >= 400:
                        txt = (await r.aread()).decode("utf-8", "replace")[:300]
                        yield ("data: " + json.dumps({"error": f"model server HTTP {r.status_code}: {txt}"}) + "\n\n").encode()
                        return
                    async for chunk in r.aiter_raw():
                        yield chunk
                finally:
                    await r.aclose()
            finally:
                if not task.done():
                    task.cancel()
                await client.aclose()

        return StreamingResponse(gen_stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    try:
        r = await client.send(req, stream=True)
    except httpx.HTTPError as e:
        await client.aclose()
        raise HTTPException(502, f"The model server isn't answering yet: {type(e).__name__}")

    async def gen():
        try:
            async for chunk in r.aiter_raw():
                yield chunk
        finally:
            await r.aclose()
            await client.aclose()

    return StreamingResponse(gen(), status_code=r.status_code,
                             media_type=r.headers.get("content-type", "application/json"))


@app.api_route("/v1/{path:path}", methods=["GET", "POST"])
async def v1(request: Request, path: str):
    return await forward(request, "v1/" + path)


@app.api_route("/api/{path:path}", methods=["GET", "POST"])
async def api(request: Request, path: str):
    return await forward(request, "api/" + path)


# ----------------------------------------------------------------------------- ASR jobs
JOBS = {}
_model = {"m": None, "label": ""}
_model_lock = threading.Lock()


def get_model():
    with _model_lock:
        if _model["m"] is None:
            from faster_whisper import WhisperModel
            name = os.environ.get("WHISPER_MODEL", "large-v3-turbo")
            try:
                _model["m"] = WhisperModel(name, device="cuda", compute_type="float16")
                _model["label"] = f"{name} on GPU"
            except Exception as e:                      # no CUDA libs / no GPU: still work, slower
                print("GPU whisper failed, falling back to CPU:", e, flush=True)
                _model["m"] = WhisperModel("small", device="cpu", compute_type="int8")
                _model["label"] = "small on CPU"
        return _model["m"]


def load_audio(path: str):
    """Decode with ffmpeg into 16 kHz mono float32. Avoids faster-whisper's PyAV decoder, whose version
    often mismatches on Kaggle/Colab (TypeError: open() got an unexpected keyword argument ...)."""
    import numpy as np
    try:
        out = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path, "-vn", "-ac", "1",
                              "-ar", "16000", "-f", "f32le", "-"], capture_output=True, check=True).stdout
        if out:
            return np.frombuffer(out, dtype=np.float32)
    except Exception as e:
        print("ffmpeg decode failed, letting faster-whisper try:", e, flush=True)
    return path


def run_asr(job_id: str, path: str, language: str):
    job = JOBS[job_id]
    try:
        if FAKE_ASR:
            for i in range(4):
                time.sleep(0.4)
                job["progress"] = (i + 1) / 4
                job["segments"].append({"start": i * 8.0, "end": i * 8.0 + 7.0,
                                        "text": f"This is fake speech segment number {i + 1} about docker containers."})
            job.update(language=language or "en", status="done")
            return
        model = get_model()
        segs, info = model.transcribe(load_audio(path), language=language or None, beam_size=5, vad_filter=True,
                                      vad_parameters={"min_silence_duration_ms": 500},
                                      condition_on_previous_text=False)
        total = max(info.duration or 1.0, 1.0)
        for s in segs:
            job["segments"].append({"start": float(s.start), "end": float(s.end), "text": s.text.strip()})
            job["progress"] = min(s.end / total, 1.0)
            job["message"] = f"Listening on the GPU... {int(s.end // 60)}:{int(s.end % 60):02d} of {int(total // 60)}:{int(total % 60):02d}"
        job.update(language=info.language, status="done", progress=1.0)
    except Exception as e:
        job.update(status="error", error=f"{type(e).__name__}: {e}")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


@app.post("/asr/start")
async def asr_start(file: UploadFile = File(...), language: str = Form("")):
    if not asr_available():
        raise HTTPException(501, "faster-whisper isn't installed on this worker.")
    job_id = uuid.uuid4().hex[:12]
    fd, path = tempfile.mkstemp(suffix=".ogg", prefix="lumi_asr_")
    with os.fdopen(fd, "wb") as f:
        while chunk := await file.read(1 << 20):
            f.write(chunk)
    JOBS[job_id] = {"status": "running", "progress": 0.0, "segments": [], "language": language,
                    "message": "Listening on the GPU...", "error": ""}
    threading.Thread(target=run_asr, args=(job_id, path, language), daemon=True).start()
    for old in list(JOBS)[:-10]:
        JOBS.pop(old, None)
    return {"job_id": job_id}


@app.get("/asr/{job_id}")
async def asr_status(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Unknown job")
    out = {k: job[k] for k in ("status", "progress", "language", "message", "error")}
    if job["status"] == "done":
        out["segments"] = job["segments"]
    return out
