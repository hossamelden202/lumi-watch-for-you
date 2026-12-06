"""
Drives the real UI in headless Chromium against the fake model: upload -> job -> summary -> chapters ->
transcript -> ask -> settings -> night mode -> mobile.  Saves screenshots and fails on any JS error.
  SERVER_PY=/path/to/venv/python python3 tests/ui_check.py  [outdir]
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import json
import urllib.request
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from test_e2e_data import AR, TOPIC_A, TOPIC_B, TOPIC_C, srt  # noqa: E402

PY = os.environ.get("SERVER_PY", sys.executable)
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="lumi_shots_"))
OUT.mkdir(parents=True, exist_ok=True)
FAKE, APP = 11998, 18081


def main():
    tmp = tempfile.mkdtemp(prefix="lumi_ui_")
    env = {**os.environ, "LUMI_DATA": tmp, "OLLAMA_URL": f"http://127.0.0.1:{FAKE}", "LUMI_MODE": "local", "FAKE_DELAY": "0.5"}
    fake = subprocess.Popen([PY, str(ROOT / "tests/fake_llm.py")], env={**env, "PORT": str(FAKE)})
    app = subprocess.Popen([PY, "-m", "uvicorn", "app.main:app", "--port", str(APP), "--log-level", "warning"], cwd=ROOT, env=env)
    base = f"http://127.0.0.1:{APP}"
    errors = []
    try:
        for _ in range(80):
            try:
                if json.load(urllib.request.urlopen(base + "/api/status"))["state"] == "ready":
                    break
            except Exception:
                pass
            time.sleep(0.4)
        en = Path(tmp, "docker-and-databases.srt"); en.write_bytes(srt(TOPIC_A * 10 + TOPIC_B * 10 + TOPIC_C * 10))
        ar = Path(tmp, "درس-الحاويات.srt"); ar.write_bytes(srt(AR * 3))

        with sync_playwright() as p:
            b = p.chromium.launch()
            ctx = b.new_context(viewport={"width": 1280, "height": 900})
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
            page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type in ("error",) else None)
            page.on("requestfailed", lambda r: errors.append(f"requestfailed: {r.url}"))

            def shot(name, full=False):
                page.wait_for_timeout(500)
                page.screenshot(path=str(OUT / f"{name}.png"), full_page=full)

            def upload(path, wait_shot=None):
                page.goto(base + "/#/")
                page.click("[data-tab=subs]")
                with page.expect_file_chooser() as fc:
                    page.click("#dz")
                fc.value.set_files(str(path))
                page.wait_for_selector(".picked")
                if wait_shot:
                    shot(wait_shot)
                page.click("#startBtn")
                page.wait_for_selector("#jobCard")

            page.goto(base + "/")
            page.wait_for_selector(".hero")
            shot("01-home-empty")

            upload(en, "02-home-file-picked")
            page.wait_for_timeout(1500)
            shot("03-job-running")
            page.wait_for_selector(".vhead", timeout=60000)
            page.wait_for_timeout(600)
            shot("04-summary", full=True)

            page.click("[data-vtab=chapters]"); shot("05-chapters")
            page.click("[data-explain='1.1']"); page.wait_for_selector("#pt-1\\.1 .expl .md:not(.streaming)", timeout=20000); page.wait_for_timeout(300)
            page.locator("#pt-1\\.1").scroll_into_view_if_needed(); shot("06-explain")
            page.click("[data-vtab=transcript]"); page.fill("#tq", "docker"); shot("07-transcript-search")

            page.click("[data-vtab=ask]")
            page.click("[data-suggest]:first-child")
            page.wait_for_selector(".msg.lumi-m:nth-child(3) .ans:not(.streaming)", timeout=20000)
            page.wait_for_selector(".src-chip")
            page.click(".src-chip"); shot("08-ask-answer")

            # shelf with two videos (Arabic)
            upload(ar)
            page.wait_for_selector(".vhead", timeout=60000)
            page.click("[data-vtab=ask]")
            page.fill("#q", "الفيديو ده بيتكلم عن إيه؟"); page.keyboard.press("Enter")
            page.wait_for_selector(".msg.lumi-m:nth-child(3) .ans:not(.streaming)", timeout=20000)
            shot("09-arabic-ask")
            page.click("[data-vtab=summary]"); shot("10-arabic-summary", full=True)

            page.goto(base + "/#/"); page.wait_for_selector(".book"); shot("11-home-shelf", full=True)

            page.click("#settingsBtn"); page.wait_for_selector("#drawer.open"); shot("12-settings-local")
            page.click("[data-mode=remote]"); page.wait_for_timeout(300)
            page.fill("#ru", f"http://127.0.0.1:{FAKE}"); page.click("#connectBtn"); page.wait_for_selector(".result.ok")
            if os.environ.get("FAKE_NICE"): page.fill("#ru", "https://happy-panda-lumi.trycloudflare.com")
            page.locator(".howto").scroll_into_view_if_needed(); shot("13-settings-remote")
            page.click("[data-mode=local]"); page.wait_for_timeout(600)
            page.click("[data-act=close-settings]")

            page.click("#themeBtn"); page.wait_for_timeout(500); shot("14-night-home", full=True)
            page.click(".book"); page.wait_for_selector(".vhead"); shot("15-night-video")
            page.click("#themeBtn")

            m = ctx.new_page(); m.set_viewport_size({"width": 390, "height": 844})
            m.on("pageerror", lambda e: errors.append(f"mobile pageerror: {e}"))
            m.goto(base + "/#/"); m.wait_for_selector(".book"); m.wait_for_timeout(500)
            m.screenshot(path=str(OUT / "16-mobile-home.png"), full_page=True)
            m.click(".book"); m.wait_for_selector(".vhead"); m.click("[data-vtab=chapters]"); m.wait_for_timeout(500)
            m.screenshot(path=str(OUT / "17-mobile-chapters.png"))
            m.evaluate("window.scrollTo(0,0)")
            overflow = m.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            print("mobile horizontal overflow px:", overflow)
            b.close()
        print("shots:", sorted(x.name for x in OUT.iterdir()))
        print("JS errors:", errors or "none")
        assert not errors
        print("UI CHECK PASSED")
    finally:
        app.terminate(); fake.terminate()


if __name__ == "__main__":
    main()
