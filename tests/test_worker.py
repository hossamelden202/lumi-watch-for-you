"""
Remote-GPU path: fake model + the real worker (fake ASR) + the real Lumi app.
Checks: health, streaming proxy, remote listening (audio -> worker -> transcript), password handling.
    python tests/test_worker.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PY = sys.executable
FAKE, WORKER, WORKER_KEY, APP = 11997, 18090, 18091, 18083


def wait(url, tries=60):
    for _ in range(tries):
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return
        except Exception:
            time.sleep(0.4)
    raise RuntimeError("never came up: " + url)


def main():
    tmp = tempfile.mkdtemp(prefix="lumi_worker_test_")
    base_env = {**os.environ, "OLLAMA_URL": f"http://127.0.0.1:{FAKE}", "LUMI_MODE": "local"}
    procs = [
        subprocess.Popen([PY, str(ROOT / "tests/fake_llm.py")], env={**base_env, "PORT": str(FAKE)}),
        subprocess.Popen([PY, "-m", "uvicorn", "lumi_worker:app", "--port", str(WORKER), "--log-level", "warning"],
                         cwd=ROOT / "worker", env={**base_env, "LUMI_FAKE_ASR": "1"}),
        subprocess.Popen([PY, "-m", "uvicorn", "lumi_worker:app", "--port", str(WORKER_KEY), "--log-level", "warning"],
                         cwd=ROOT / "worker", env={**base_env, "LUMI_FAKE_ASR": "1", "LUMI_KEY": "s3cret"}),
        subprocess.Popen([PY, "-m", "uvicorn", "app.main:app", "--port", str(APP), "--log-level", "warning"], cwd=ROOT,
                         env={**base_env, "LUMI_DATA": tmp}),
    ]
    try:
        for u in (f"http://127.0.0.1:{FAKE}/stats", f"http://127.0.0.1:{WORKER}/health",
                  f"http://127.0.0.1:{WORKER_KEY}/health", f"http://127.0.0.1:{APP}/api/health"):
            wait(u)
        c = httpx.Client(base_url=f"http://127.0.0.1:{APP}", timeout=60)
        w = f"http://127.0.0.1:{WORKER}"

        h = httpx.get(w + "/health").json()
        print("worker health:", h)
        assert h["lumi_worker"] and h["ollama_up"] and h["asr"]

        # streaming proxy: SSE passes through the worker untouched
        with httpx.stream("POST", w + "/v1/chat/completions", json={"model": "x", "stream": True,
                          "messages": [{"role": "user", "content": "hi"}]}) as r:
            lines = [l for l in r.iter_lines() if l.startswith("data:")]
        assert lines[-1].strip() == "data: [DONE]" and len(lines) >= 2
        emb = httpx.post(w + "/v1/embeddings", json={"model": "bge-m3", "input": ["a", "b"]}).json()
        assert len(emb["data"]) == 2

        # password-protected worker
        bad = c.post("/api/settings/test", json={"remote_url": f"http://127.0.0.1:{WORKER_KEY}"}).json()
        print("no key ->", bad["message"])
        assert not bad["ok"] and "password" in bad["message"].lower()
        good = c.post("/api/settings/test", json={"remote_url": f"http://127.0.0.1:{WORKER_KEY}", "remote_key": "s3cret"}).json()
        assert good["ok"]

        # connect Lumi to the open worker, then send real audio
        s = c.put("/api/settings", json={"mode": "remote", "remote_url": w}).json()
        assert s["health"]["ok"] and s["settings"]["remote_asr"] is True
        wav = Path(tmp) / "tone.wav"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=6", str(wav)], check=True)
        r = c.post("/api/jobs", data={"kind": "media", "language": "auto"}, files={"file": ("tone.wav", wav.read_bytes())})
        jid = r.json()["job_id"]
        for _ in range(120):
            j = c.get(f"/api/jobs/{jid}").json()
            if j["status"] in ("done", "error"):
                break
            time.sleep(0.3)
        print("job:", j["status"], j.get("error") or "")
        assert j["status"] == "done", j
        rec = c.get(f"/api/videos/{j['video_id']}").json()
        print("source:", rec["source_label"], "| lines:", len(rec["transcript"]), "| remote:", rec["made_with"]["remote"])
        assert "remote GPU" in rec["source_label"] and len(rec["transcript"]) == 4 and rec["made_with"]["remote"]

        # remote ask works through the proxy
        with c.stream("POST", f"/api/videos/{rec['id']}/ask", json={"question": "what is said?"}) as r:
            evs = [json.loads(l[5:]) for l in r.iter_lines() if l.startswith("data:")]
        assert evs[-1]["t"] == "done" and evs[-1]["answer"]

        # dead link -> friendly
        d = c.post("/api/settings/test", json={"remote_url": "http://127.0.0.1:9"}).json()
        assert not d["ok"] and "reach" in d["message"]
        print("\nWORKER TESTS PASSED")
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    main()
