"""
Remote-by-default: no mode set -> needs_link + friendly job failure; launcher env (LUMI_MODE/LUMI_REMOTE_URL) -> ready.
    python tests/test_remote_default.py
"""
import os, subprocess, sys, tempfile, time
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
FAKE, WORKER, A1, A2 = 11981, 18095, 18096, 18097


def wait(url, tries=60):
    for _ in range(tries):
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return
        except Exception:
            time.sleep(0.4)
    raise RuntimeError("never came up: " + url)


def app(port, extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("LUMI_")}
    env.update({"LUMI_DATA": tempfile.mkdtemp(prefix="lumi_rd_"), "OLLAMA_URL": f"http://127.0.0.1:{FAKE}", **extra})
    return subprocess.Popen([PY, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=env)


def main():
    base = {**os.environ, "OLLAMA_URL": f"http://127.0.0.1:{FAKE}"}
    procs = [
        subprocess.Popen([PY, str(ROOT / "tests/fake_llm.py")], env={**base, "PORT": str(FAKE)}),
        subprocess.Popen([PY, "-m", "uvicorn", "lumi_worker:app", "--port", str(WORKER), "--log-level", "warning"],
                         cwd=ROOT / "worker", env={**base, "LUMI_FAKE_ASR": "1"}),
        app(A1, {}),
        app(A2, {"LUMI_MODE": "remote", "LUMI_REMOTE_URL": f"http://127.0.0.1:{WORKER}"}),
    ]
    try:
        for u in (f"http://127.0.0.1:{FAKE}/stats", f"http://127.0.0.1:{WORKER}/health",
                  f"http://127.0.0.1:{A1}/api/health", f"http://127.0.0.1:{A2}/api/health"):
            wait(u)
        # 1) nothing configured: remote is the default, asks for a link, never touches Ollama
        c = httpx.Client(base_url=f"http://127.0.0.1:{A1}", timeout=30)
        st = c.get("/api/status").json(); print("default status:", st)
        assert st["state"] == "needs_link"
        assert c.get("/api/settings").json()["settings"]["mode"] == "remote"
        srt = "".join(f"{i}\n00:00:{i*4:02d},000 --> 00:00:{i*4+3:02d},000\nThis is sentence number {i} about cooking pasta.\n\n" for i in range(1, 6))
        r = c.post("/api/jobs", data={"kind": "subs", "language": "auto"}, files={"file": ("x.srt", srt.encode())})
        jid = r.json()["job_id"]
        for _ in range(100):
            j = c.get(f"/api/jobs/{jid}").json()
            if j["status"] in ("done", "error"): break
            time.sleep(0.3)
        print("job without link:", j["status"], "|", j.get("error"))
        assert j["status"] == "error" and j.get("error") and "link" in j["error"].lower()
        # 2) launcher chose remote + link: ready, listening on the remote worker
        c2 = httpx.Client(base_url=f"http://127.0.0.1:{A2}", timeout=30)
        for _ in range(100):
            st = c2.get("/api/status").json()
            if st["state"] == "ready": break
            time.sleep(0.3)
        print("env status:", st)
        assert st["state"] == "ready"
        for _ in range(100):
            s = c2.get("/api/settings").json()["settings"]
            if s["remote_asr"]: break
            time.sleep(0.3)
        assert s["mode"] == "remote" and s["remote_asr"] is True
        print("\nREMOTE-DEFAULT TESTS PASSED")
    finally:
        for p in procs: p.terminate()


if __name__ == "__main__":
    main()
