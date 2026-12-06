"""Builds app/static/lumi_remote_gpu.ipynb (the Kaggle / Colab notebook) from worker/lumi_worker.py.
Run:  python worker/build_notebook.py
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "app" / "static" / "lumi_remote_gpu.ipynb"


def md(text):
    return {"cell_type": "markdown", "metadata": {}, "source": text.strip("\n").splitlines(True)}


def code(text):
    return {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
            "source": text.strip("\n").splitlines(True)}


INTRO = """
# 🌸 Lumi · remote GPU

Gives your Lumi app a bigger brain on a free GPU. **You only have to do this:**

1. Turn on a **GPU** (Kaggle: *Settings → Accelerator → GPU T4* and *Internet → On* · Colab: *Runtime → Change runtime type → T4 GPU*).
2. Press **Run all**.
3. Wait for the big box at the bottom of the last cell. Copy the link in it.
4. In Lumi: ⚙️ Settings → **Remote GPU** → paste the link → **Connect**.

Keep this tab open while you use Lumi. Stop the notebook when you're done.
"""

SETTINGS_AND_RUN = '''
# ───────────── you can ignore everything in this box ─────────────
LLM_MODEL    = "qwen2.5:7b"     # the brain. Other good picks: "gemma3:12b" (better Arabic), "qwen2.5:3b" (fastest)
EMBED_MODEL  = "bge-m3"         # the memory (understands Arabic + English)
PASSWORD     = ""               # optional: set one and type the same in Lumi's key field
NGROK_TOKEN  = ""               # optional: only if you prefer ngrok. Empty = free Cloudflare link, no sign-up
# ──────────────────────────────────────────────────────────────

import os, re, shutil, subprocess, sys, time, urllib.request

def sh(cmd):
    print("$", cmd, flush=True)
    subprocess.run(cmd, shell=True, check=True)

def wait_http(url, seconds=180, what="service"):
    t0 = time.time()
    while time.time() - t0 < seconds:
        try:
            urllib.request.urlopen(url, timeout=3)
            return
        except Exception:
            time.sleep(1.5)
    raise RuntimeError(f"{what} did not start. Look at the log files next to this notebook.")

# 1 ── python packages ───────────────────────────────────────────
sh(f"{sys.executable} -m pip install -q fastapi 'uvicorn[standard]' httpx python-multipart faster-whisper 'av>=14' "
   f"nvidia-cublas-cu12 'nvidia-cudnn-cu12>=9,<10'" + (" pyngrok" if NGROK_TOKEN else ""))

# 2 ── Ollama (the thing that runs the language model) ───────────
if not shutil.which("ollama"):
    sh("apt-get update -qq && apt-get install -y -qq zstd pciutils > /dev/null")
    sh("curl -fsSL https://ollama.com/install.sh | sh")
env = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_KEEP_ALIVE": "-1",
       "OLLAMA_CONTEXT_LENGTH": "8192", "OLLAMA_NUM_PARALLEL": "2"}
subprocess.Popen(["ollama", "serve"], env=env, stdout=open("ollama.log", "w"), stderr=subprocess.STDOUT)
wait_http("http://127.0.0.1:11434/api/tags", what="Ollama")
sh(f"ollama pull {LLM_MODEL}")
sh(f"ollama pull {EMBED_MODEL}")

# 3 ── the Lumi worker (proxy to Ollama + GPU speech recognition) ─
libs = []
for mod in ("nvidia.cublas.lib", "nvidia.cudnn.lib"):
    try:
        libs += list(__import__(mod, fromlist=["x"]).__path__)
    except Exception:
        pass
wenv = {**env, "LUMI_LLM": LLM_MODEL, "LUMI_EMBED": EMBED_MODEL, "LUMI_KEY": PASSWORD,
        "LD_LIBRARY_PATH": ":".join(libs + [os.environ.get("LD_LIBRARY_PATH", "")])}
subprocess.Popen([sys.executable, "-m", "uvicorn", "lumi_worker:app", "--host", "127.0.0.1", "--port", "8000"],
                 env=wenv, stdout=open("worker.log", "w"), stderr=subprocess.STDOUT)
wait_http("http://127.0.0.1:8000/health", what="the Lumi worker")

# 4 ── a public link to it ───────────────────────────────────────
url = None
if NGROK_TOKEN:
    from pyngrok import ngrok
    ngrok.set_auth_token(NGROK_TOKEN)
    url = ngrok.connect(8000).public_url
else:
    if not os.path.exists("cloudflared"):
        sh("curl -fsSL -o cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 && chmod +x cloudflared")
    subprocess.Popen(["./cloudflared", "tunnel", "--url", "http://127.0.0.1:8000", "--no-autoupdate"],
                     stdout=open("tunnel.log", "w"), stderr=subprocess.STDOUT)
    for _ in range(60):
        time.sleep(1)
        m = re.search(r"https://[a-z0-9-]+\\.trycloudflare\\.com", open("tunnel.log").read())
        if m:
            url = m.group(0)
            break
if not url:
    raise RuntimeError("Couldn't create the link. Open tunnel.log to see why (or set NGROK_TOKEN above).")

bar = "═" * 62
print(f"\\n╔{bar}╗\\n   ✅  Lumi's remote GPU is ready!\\n\\n   Copy this link into Lumi → Settings → Remote GPU:\\n\\n       {url}\\n" +
      (f"\\n   Password: {PASSWORD}\\n" if PASSWORD else "") +
      f"\\n   Keep this tab open. Stop the notebook when you're done.\\n╚{bar}╝")
'''


def main():
    worker = (HERE / "lumi_worker.py").read_text("utf-8")
    nb = {
        "nbformat": 4, "nbformat_minor": 5,
        "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                     "language_info": {"name": "python"}, "accelerator": "GPU",
                     "colab": {"provenance": [], "gpuType": "T4"}},
        "cells": [md(INTRO),
                  code("%%writefile lumi_worker.py\n" + worker),
                  code(SETTINGS_AND_RUN)],
    }
    OUT.write_text(json.dumps(nb, indent=1, ensure_ascii=False), "utf-8")
    print("wrote", OUT, f"({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
