"""
End-to-end test: fake model server + the real Lumi app, driven over HTTP.
    python tests/test_e2e.py            # clean model
    FAKE_CHINESE=1 python tests/test_e2e.py   # model that leaks Chinese - Lumi must still return clean text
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
LEAK = os.environ.get("FAKE_CHINESE") == "1"
FAKE_PORT, APP_PORT = 11999, 18080


def srt(lines):
    out = []
    t = 0
    for i, text in enumerate(lines, 1):
        a, b = t, t + 6
        f = lambda s: f"00:{s // 60:02d}:{s % 60:02d},000"
        out.append(f"{i}\n{f(a)} --> {f(b)}\n{text}\n")
        t = b + 1
    return "\n".join(out).encode("utf-8")


TOPIC_A = ["The speaker starts by explaining how docker containers isolate applications.",
           "Containers share the host kernel and start in under a second.",
           "An image is a layered snapshot used to create containers every time."]
TOPIC_B = ["Now we move to databases and how postgres stores rows on disk.",
           "Indexes make lookups fast but slow down writes a little bit.",
           "Transactions guarantee that either everything is saved or nothing is."]
TOPIC_C = ["Finally we talk about monitoring with prometheus and grafana dashboards.",
           "Metrics are scraped every fifteen seconds from each service endpoint.",
           "Alerts fire when latency goes above the agreed threshold for five minutes."]
AR = ["النهارده هنتكلم عن الحاويات وإزاي بتعزل التطبيقات عن بعض.", "الحاوية بتشارك نواة النظام وبتشتغل في ثانية.",
      "الصورة هي نسخة جاهزة بنعمل منها حاويات كتير."] * 3


def main():
    tmp = tempfile.mkdtemp(prefix="lumi_test_")
    env = {**os.environ, "LUMI_DATA": tmp, "OLLAMA_URL": f"http://127.0.0.1:{FAKE_PORT}", "LUMI_MODE": "local"}
    fake = subprocess.Popen([PY, str(ROOT / "tests" / "fake_llm.py")], env={**env, "PORT": str(FAKE_PORT)})
    app = subprocess.Popen([PY, "-m", "uvicorn", "app.main:app", "--port", str(APP_PORT), "--log-level", "warning"],
                           cwd=ROOT, env=env)
    base = f"http://127.0.0.1:{APP_PORT}"
    c = httpx.Client(base_url=base, timeout=60)
    try:
        for _ in range(60):
            try:
                if c.get("/api/health").status_code == 200 and httpx.get(f"http://127.0.0.1:{FAKE_PORT}/stats").status_code == 200:
                    break
            except Exception:
                time.sleep(0.5)
        # model readiness (fake says both models exist -> ready quickly)
        for _ in range(40):
            st = c.get("/api/status").json()
            if st["state"] == "ready":
                break
            time.sleep(0.5)
        assert st["state"] == "ready", st
        print("status:", st["state"], st["model"])

        def run(name, data, lang, kind="subs", expect_ar=False):
            r = c.post("/api/jobs", data={"kind": kind, "language": lang}, files={"file": (name, data)})
            r.raise_for_status()
            jid = r.json()["job_id"]
            seen = []
            for _ in range(240):
                j = c.get(f"/api/jobs/{jid}").json()
                seen.append(j["stage"])
                if j["status"] in ("done", "error", "cancelled"):
                    break
                time.sleep(0.25)
            assert j["status"] == "done", j
            vid = j["video_id"]
            rec = c.get(f"/api/videos/{vid}").json()
            print(f"  {name}: chapters={len(rec['chapters'])} parts={sum(len(x['parts']) for x in rec['chapters'])} "
                  f"stages={sorted(set(seen))} lang={rec['language']}")
            assert rec["chapters"] and rec["tldr"] and rec["takeaways"] and rec["summary_detailed"]
            assert rec["emoji"]
            blob = json.dumps(rec, ensure_ascii=False)
            from app import langguard as lg
            assert not lg.has_cjk(blob), "CHINESE LEAKED INTO THE SAVED VIDEO"
            return vid, rec

        print("English subtitles")
        vid, rec = run("lecture.srt", srt(TOPIC_A * 10 + TOPIC_B * 10 + TOPIC_C * 10), "auto")
        assert rec["language"] == "en"
        assert len(rec["chapters"]) >= 2, "expected the topic changes to create chapters"

        print("Arabic subtitles (answer language auto -> Arabic)")
        vid_ar, rec_ar = run("درس.srt", srt(AR), "auto")
        assert rec_ar["language"] == "ar"
        assert "اكتب" not in rec_ar["tldr"]

        print("plain text file (no timestamps)")
        vid_t, rec_t = run("notes.txt", ("\n\n".join(" ".join(TOPIC_A) for _ in range(6))).encode(), "en")
        assert rec_t["timed"] is False

        def sse(path, body):
            evs = []
            with c.stream("POST", path, json=body) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if line.startswith("data:"):
                        evs.append(json.loads(line[5:]))
            return evs

        from app import langguard as lg
        print("ask (English)")
        evs = sse(f"/api/videos/{vid}/ask", {"question": "What is this video about?"})
        kinds = [e["t"] for e in evs]
        assert kinds[0] == "status" and "sources" in kinds and kinds[-1] == "done", kinds
        ans = "".join(e["v"] for e in evs if e["t"] == "token" and True)
        if "reset" in kinds:                      # keep only what came after the last reset
            last = len(kinds) - 1 - kinds[::-1].index("reset")
            ans = "".join(e["v"] for e in evs[last:] if e["t"] == "token")
        final = [e for e in evs if e["t"] == "done"][-1]["answer"]
        print("  answer:", final[:90].replace("\n", " "), "| reset:", "reset" in kinds)
        assert final and not lg.has_cjk(final) and not lg.has_cjk(ans)
        if LEAK:
            assert "reset" in kinds, "expected the guard to reset a leaking stream"

        print("ask (Arabic question)")
        evs = sse(f"/api/videos/{vid_ar}/ask", {"question": "الفيديو ده بيتكلم عن إيه؟"})
        final = [e for e in evs if e["t"] == "done"][-1]["answer"]
        print("  answer:", final[:90])
        assert lg.lang_ok(final, "ar") and not lg.has_cjk(final)

        print("follow-up question uses history")
        evs = sse(f"/api/videos/{vid}/ask", {"question": "and why does it matter?"})
        assert [e for e in evs if e["t"] == "done"]

        print("explain a part (and cache)")
        pid = rec["chapters"][0]["parts"][0]["id"]
        evs = sse(f"/api/videos/{vid}/explain", {"id": pid})
        final = [e for e in evs if e["t"] == "done"][-1]["answer"]
        assert final and not lg.has_cjk(final)
        evs2 = sse(f"/api/videos/{vid}/explain", {"id": pid})
        assert evs2[-1].get("cached") is True

        print("persistence: chat saved, shelf lists 3 videos, export works")
        rec2 = c.get(f"/api/videos/{vid}").json()
        assert len(rec2["chat"]) == 2 and rec2["explanations"][pid]
        assert len(c.get("/api/videos").json()["videos"]) == 3
        md = c.get(f"/api/videos/{vid}/export.md")
        assert md.status_code == 200 and "## Chapters" in md.text

        print("settings: remote mode round trip against the fake worker")
        r = c.post("/api/settings/test", json={"remote_url": f"127.0.0.1:{FAKE_PORT}/v1/"}).json()
        print("  test ->", r["ok"], r["message"], r["gpu"])
        assert r["url"].startswith("https://") is True
        r = c.post("/api/settings/test", json={"remote_url": f"http://127.0.0.1:{FAKE_PORT}"}).json()
        assert r["ok"] and r["kind"] == "lumi-worker" and r["gpu"]
        bad = c.post("/api/settings/test", json={"remote_url": "http://127.0.0.1:1"}).json()
        assert not bad["ok"] and bad["message"]
        c.put("/api/settings", json={"mode": "remote", "remote_url": f"http://127.0.0.1:{FAKE_PORT}"})
        st = c.get("/api/status").json()
        assert st["mode"] == "remote" and st["state"] == "ready", st
        evs = sse(f"/api/videos/{vid}/ask", {"question": "What does it say about postgres?"})
        assert [e for e in evs if e["t"] == "done"]
        s = c.get("/api/settings").json()["settings"]
        assert "remote_key" not in s
        c.post("/api/settings/reset")
        assert c.get("/api/settings").json()["settings"]["mode"] == "local"

        print("cancel + delete")
        r = c.post("/api/jobs", data={"kind": "subs"}, files={"file": ("x.srt", srt(TOPIC_A * 8))})
        c.post(f"/api/jobs/{r.json()['job_id']}/cancel")
        time.sleep(1.5)
        js = c.get(f"/api/jobs/{r.json()['job_id']}").json()
        print("  job after cancel:", js["status"], js.get("message"), js.get("error"), js.get("details"))
        assert js["status"] in ("cancelled", "done"), js
        assert c.delete(f"/api/videos/{vid_t}").status_code == 200
        assert c.get(f"/api/videos/{vid_t}").status_code == 404

        # data folders deleted while running (what happened with ./data): uploads must still work
        import shutil
        for sub in ("tmp", "library"):
            shutil.rmtree(os.path.join(tmp, sub), ignore_errors=True)
        r = c.post("/api/jobs", data={"kind": "subs", "language": "auto"}, files={"file": ("again.srt", srt(TOPIC_A * 8))})
        assert r.status_code == 200, r.text
        jid = r.json()["job_id"]
        for _ in range(200):
            j = c.get(f"/api/jobs/{jid}").json()
            if j["status"] in ("done", "error"):
                break
            time.sleep(0.3)
        assert j["status"] == "done", j
        print("survives deleted data folders")

        print("bad input is friendly")
        r = c.post("/api/jobs", data={"kind": "youtube", "url": "https://example.com/x"})
        assert r.status_code == 400
        r = c.post("/api/jobs", data={"kind": "subs"}, files={"file": ("e.srt", b"")})
        assert r.status_code == 400

        stats = httpx.get(f"http://127.0.0.1:{FAKE_PORT}/stats").json()
        print("fake model stats:", stats)
        if LEAK:
            assert stats["leaks"] > 0 and stats["retries"] > 0
        print("\nALL E2E CHECKS PASSED", "(with Chinese leaks injected)" if LEAK else "")
    finally:
        app.terminate()
        fake.terminate()


if __name__ == "__main__":
    main()
