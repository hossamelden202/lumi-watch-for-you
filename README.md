<div align="center">

# 🌸 Lumi — your cozy video companion

**Drop a YouTube link, a video/audio file, or subtitles. Lumi watches it for you and gives you chapters, summaries, a searchable transcript, and a chat where you can ask questions about the video — in English or Arabic (including Egyptian).**

Runs on a **free remote GPU** (Kaggle / Colab / any OpenAI-compatible server) or **fully local with Ollama**. Dockerized. One command to start.

<img src="docs/img/home.png" alt="Lumi home screen" width="820">

</div>

---

## Table of contents

1. [Features](#features)
2. [Quick start](#quick-start)
3. [A tour of the app](#a-tour-of-the-app)
4. [Choosing, changing and adding LLMs](#choosing-changing-and-adding-llms)
5. [Remote GPU guide (Kaggle / Colab)](#remote-gpu-guide-kaggle--colab)
6. [What we built and why (the story)](#what-we-built-and-why-the-story)
7. [Architecture](#architecture)
8. [Configuration reference](#configuration-reference)
9. [HTTP API](#http-api)
10. [Project structure](#project-structure)
11. [Tests](#tests)
12. [Troubleshooting](#troubleshooting)
13. [Known limits](#known-limits)

---

## Features

| | |
|---|---|
| 🎬 **Any input** | YouTube link, video or audio file, or subtitle files (`.srt`, `.vtt`, `.txt`). Subtitles are the fastest: no listening needed. |
| 🗺️ **Chapters and parts** | Lumi finds topic changes (TextTiling on embeddings), builds chapters and sub-parts, and titles/summarises each one. |
| ⭐ **Smart summary** | A one-paragraph "in a nutshell", five "things worth remembering" sticky notes, a colour timeline, and a detailed write-up. |
| 🔍 **Explain this part** | One click streams a plain-language explanation of any part of the video. |
| 📜 **Searchable transcript** | Timestamped, searchable, with click-to-jump from every answer's sources. |
| 💬 **Ask Lumi** | Chat with the video. Hybrid retrieval (embeddings + BM25) finds the right moments; answers stream in with clickable `[S1]` source chips. Follow-up questions are rewritten into standalone ones. |
| 🌍 **English, Arabic, Egyptian** | Auto-detects the language. **A language guard makes sure Chinese never leaks into Arabic/English output** (see [the guard](#the-language-guard)). |
| ☁️ **Remote or local brain** | Default: a remote GPU you connect with one pasted link. Alternative: Ollama on your computer. Switch any time. |
| 🧠 **Pick any model** | `./start.sh` shows a menu built from one list. Adding a model is a one-line edit. |
| 📚 **Your shelf** | Every video is saved (JSON + embeddings on disk) with its chat history. Export any video as Markdown. |
| 🎨 **A cosy UI** | Pastel design system, day / night / auto theme, four accent colours, a mascot with moods, Arabic right-to-left, mobile friendly. Fonts are self-hosted (works offline). |
| 🐳 **Dockerized** | `docker compose` with an optional Ollama profile, an optional NVIDIA GPU override, and an interactive launcher. |

---

## Quick start

You need **Docker** (Docker Desktop on Mac/Windows, Docker Engine on Linux). Nothing else.

```bash
git clone <your-repo-url> lumi
cd lumi
./start.sh            # Mac / Linux
# start.bat           # Windows: double-click it
```

The launcher asks one question, then builds and starts everything:

```
  Lumi - how should I think this time?

   1) Remote GPU            Kaggle / Colab / cloud link. Nothing heavy downloaded here.
   2) Ollama qwen2.5:3b     balanced default, decent Arabic  (~1.9 GB)
   3) Ollama gemma3:1b      smallest and fastest, weaker (esp. Arabic)  (~0.8 GB)
   4) Ollama gemma3:4b      better Arabic, still light  (~3.3 GB)
   5) Ollama qwen2.5:7b     smartest here, wants 8 GB+ RAM  (~4.7 GB)

  Type a number and press Enter [1]:
```

Then open **http://localhost:8080**.

* **Option 1 (default, press Enter)**: no Ollama container is created, nothing heavy is downloaded. The launcher asks for your notebook link, or you can press Enter and paste it in the app later (the app opens a 4-step guide by itself).
* **Options 2-5**: Lumi starts an Ollama container and downloads the model once (plus the `bge-m3` memory model, ~1.2 GB). The app shows a progress bar and you can already add subtitles while it downloads.
* The launcher **remembers your last choice and link**: next time just press Enter.

Skip the question with arguments:

```bash
./start.sh remote https://your-link.trycloudflare.com   # remote GPU, with the link
./start.sh remote                                       # remote GPU, keep the saved link
./start.sh 3b                                           # a key from the MODELS list
./start.sh ollama:llama3.2:3b                           # ANY Ollama model, no editing needed
```

Useful commands:

```bash
docker compose logs -f lumi              # watch the app
docker compose --profile ollama down     # stop everything (also the Ollama container)
```

> **Linux note:** if Docker says `permission denied`, add yourself to the docker group once:
> `sudo usermod -aG docker $USER && newgrp docker` (or run `sudo ./start.sh`).
> The launcher runs the container as *your* user, so `./data` is never root-owned.

### Run without Docker (development)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt            # + install ffmpeg on your system
LUMI_MODE=local OLLAMA_URL=http://localhost:11434 LUMI_DATA=./data uvicorn app.main:app --port 8080
```

---

## A tour of the app

**1. Add a video.** Paste a link, drop a file, or drop subtitles. Pick a language or leave it on Auto.

<img src="docs/img/working.png" alt="Lumi working on a video" width="760">

**2. The summary.** A nutshell, a colour timeline (click a colour to jump to that chapter), sticky-note takeaways, and an expandable detailed version.

<img src="docs/img/summary.png" alt="Summary tab" width="760">

**3. Chapters and parts, with "Explain this part".**

<img src="docs/img/chapters.png" alt="Chapters tab" width="760">

<img src="docs/img/explain.png" alt="Explain this part" width="760">

**4. Ask Lumi.** Streaming answers with clickable source moments.

<img src="docs/img/ask.png" alt="Ask Lumi" width="760">

**5. Arabic works properly** (right-to-left, Arabic fonts, answers in Arabic or Egyptian dialect).

<img src="docs/img/arabic.png" alt="Arabic summary" width="760">

**6. Your shelf, night mode, and mobile.**

<img src="docs/img/shelf.png" alt="Shelf" width="760">

<p>
<img src="docs/img/night.png" alt="Night mode" width="520">
<img src="docs/img/mobile.png" alt="Mobile" width="200">
</p>

**7. Settings that never confuse.** Everything has a working default; you never *have* to open this.

<p>
<img src="docs/img/settings-remote.png" alt="Remote GPU settings with the 4-step guide" width="420">
<img src="docs/img/settings-local.png" alt="Local settings" width="420">
</p>

> The screenshots were taken with a stub model that returns sample text, only to show the layout. Real content depends on your model and video.

---

## Choosing, changing and adding LLMs

There are **four places** where a model is chosen. From most to least common:

### 1. The launcher menu (`start.sh` / `start.ps1`): pick at start-up

Run `./start.sh` and type a number. Your choice is written to `.env` (`LUMI_MODE`, `LUMI_MODEL`, `COMPOSE_PROFILES`) and applied **at every launch**.

### 2. Add more models to the menu (one line)

Open `start.sh` and edit the `MODELS` list at the top:

```bash
MODELS=(
  "3b|qwen2.5:3b|Qwen 2.5 3B|balanced default, decent Arabic|~1.9 GB"
  "1b|gemma3:1b|Gemma 3 1B|smallest and fastest, weaker (esp. Arabic)|~0.8 GB"
  "4b|gemma3:4b|Gemma 3 4B|better Arabic, still light|~3.3 GB"
  "7b|qwen2.5:7b|Qwen 2.5 7B|smartest here, wants 8 GB+ RAM|~4.7 GB"
  # add yours below ↓
  "llama|llama3.2:3b|Llama 3.2 3B|fast English|~2.0 GB"
  "mistral|mistral:7b|Mistral 7B|solid all-rounder|~4.1 GB"
)
```

Each line is `"key|ollama-model-name|label|note|download size"`:

| Field | Meaning |
|---|---|
| `key` | What you type after `./start.sh` (`./start.sh llama`). Unique, no spaces. |
| `ollama-model-name` | The exact name from <https://ollama.com/library>, e.g. `llama3.2:3b`. |
| `label`, `note`, `size` | Only shown in the menu. |

The menu numbers itself from the list (remote is always #1), so nothing else needs changing. **Windows:** make the same edit in the `$Models` list at the top of `start.ps1`.

Don't want to edit anything? Use any Ollama model directly: `./start.sh ollama:phi3:mini`.

> **Which model should I pick?** Lumi asks the model for strict JSON (chapters) and for answers in Arabic/English only. Bigger is better at both. `qwen2.5:3b` is the best light default; `gemma3:4b` is nicer in Arabic; `gemma3:1b` works but is weak, especially in Arabic and on JSON. Anything below ~3B will struggle with long videos.

### 3. Change the model from inside the app

⚙️ Settings → **Advanced** → *local model* (e.g. `gemma3:4b`). Lumi downloads it for you. For a remote server, the same panel has *remote model* (empty = auto-detect).

### 4. Change the model on the remote GPU (Kaggle / Colab)

Top of the notebook's last cell:

```python
LLM_MODEL   = "qwen2.5:7b"   # the brain. Try "gemma3:12b" (better Arabic) or "qwen2.5:3b" (fastest)
EMBED_MODEL = "bge-m3"       # the memory (Arabic + English)
PASSWORD    = ""             # optional shared password
NGROK_TOKEN = ""             # optional; empty = free Cloudflare link
```

Change `LLM_MODEL`, press **Run all**, paste the new link.

### Using other servers (vLLM, LM Studio, a cloud box, ...)

Anything that speaks the OpenAI API (`/v1/chat/completions`, `/v1/embeddings`) works: paste its base URL in ⚙️ Settings → Remote GPU (add the API key if it needs one). Without the Lumi worker, listening (speech recognition) stays on your computer.

### Changing the embedding ("memory") model

Default `bge-m3` (multilingual). Set `LUMI_EMBED_MODEL` in `.env` (local) or `EMBED_MODEL` in the notebook (remote). If embeddings are ever unavailable Lumi falls back to a time-based chapter split and BM25 search, so it keeps working.

### Using your NVIDIA GPU locally

Pick a local model (2-5), then:

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build   # needs the NVIDIA Container Toolkit
```

### Already have Ollama installed on your computer?

Pick a local model in the launcher, then in `.env` put `OLLAMA_URL=http://host.docker.internal:11434` and run `docker compose up -d --no-deps lumi`. (Best on a Mac, where Docker can't use the Mac GPU.)

---

## Remote GPU guide (Kaggle / Colab)

The same four steps are shown inside the app (⚙️ Settings → Remote GPU):

<img src="docs/img/settings-remote.png" alt="The in-app guide" width="420">

1. **Get the notebook.** Download `lumi_remote_gpu.ipynb` (button in Settings; also in `app/static/`) and import it into **Kaggle** or **Colab**.
2. **Turn on the GPU.** Kaggle: *Settings → Accelerator → GPU T4* and *Internet → On*. Colab: *Runtime → Change runtime type → T4 GPU*.
3. **Run all.** After about 5-10 minutes the last cell prints a link like `https://….trycloudflare.com`.
4. **Paste the link** in Lumi (launcher or Settings) → **Connect**.

The remote GPU then does **both** the thinking (Ollama) and the listening (GPU Whisper `large-v3-turbo`).

Keep the notebook tab open while you use Lumi; Kaggle/Colab sessions end, and then you run it again and paste the new link. Anyone with the link can use your GPU: stop the notebook when you're done, or set `PASSWORD` in the notebook and type the same into Lumi's key field.

**How the tunnel is kept alive:** free tunnels (Cloudflare) drop a request after ~100 s of silence. So (a) listening is a *polling job* (`/asr/start`, `/asr/{id}`) instead of one long request, and (b) every model call is *streamed*, with the worker sending keep-alive comments while the model is loading or reading a long prompt. Gateway errors (502/503/504/524) are retried automatically.

---

## What we built and why (the story)

This project started as a **Streamlit app (`video_app.py`) plus a Kaggle notebook** that served Qwen2.5-3B, bge-m3 and whisper-egy through ngrok. It worked only when Kaggle and ngrok were both running, the UI was plain, and Chinese characters often showed up in Arabic and English answers. We rebuilt it end to end:

| Before | Now |
|---|---|
| Chinese text leaked into Arabic/English output | A **language guard** around every model call (details below). Chinese never reaches the screen. |
| Needed Kaggle + ngrok running to do anything | **Remote GPU is the default** with a guided link flow, **or** Ollama locally, chosen in one keypress at launch. Nothing heavy is pulled unless you choose it. |
| 3 Arabic ASR engines to choose between | **One** automatic speech model (faster-whisper): `small` on CPU, `large-v3-turbo` on GPU. Nothing to pick. |
| Streamlit | A custom **FastAPI + vanilla JS** single-page app with a pastel design system, night mode, accent colours, Arabic RTL, mobile layout. No build step. |
| Answers appeared all at once | **Streaming** answers with clickable `[S1]` sources |
| Whole thing in one long script | Small modules: transcript, pipeline, RAG, store, guard, LLM client, worker |
| Manual setup | **Docker Compose** + interactive launcher + `.env` memory |

Along the way we also hardened things we hit in real use: Kaggle's old `av` package breaking Whisper (we decode audio with ffmpeg instead), Cloudflare 524 timeouts (streaming + keep-alives + retries), a deleted `./data` folder causing a 500 on upload (folders are re-created on demand, container runs as your user), videos without an audio track (clear message), and YouTube rate limits (clear message, plus chunked downloads and a JS runtime for yt-dlp).

---

## Architecture

### The big picture

```mermaid
flowchart LR
    U([Browser<br/>vanilla JS SPA]) -- "REST + SSE" --> A

    subgraph D[Docker Compose]
      A["lumi (FastAPI)<br/>app/main.py"]
      O["ollama (optional profile)<br/>local LLM + embeddings"]
      V[("./data volume<br/>library · settings · tmp")]
      A --- V
      A -. "OpenAI-compatible<br/>/v1/chat · /v1/embeddings" .-> O
    end

    A -. "same API over a tunnel<br/>+ /asr jobs" .-> W

    subgraph R["Remote GPU (Kaggle / Colab / cloud)"]
      W["lumi_worker (FastAPI)<br/>proxy + GPU Whisper"]
      OR["Ollama<br/>qwen2.5:7b · bge-m3"]
      W --> OR
    end
    T{{"Cloudflare quick tunnel"}} --- W
```

One client (`app/llm.py`) speaks the **OpenAI-compatible API**, so local Ollama, the remote worker and any third-party server are interchangeable. Whether the brain is local or remote is a single setting (`mode`).

### The pipeline (what happens when you add a video)

```mermaid
flowchart TD
    I["Input<br/>YouTube link · media file · subtitles"] --> T1{kind?}
    T1 -- subtitles --> P1[parse .srt/.vtt/.txt]
    T1 -- YouTube --> Y["yt-dlp<br/>captions or audio"]
    T1 -- media --> F["ffmpeg → mono 16 kHz"]
    Y --> F
    F --> ASR{"ASR where?"}
    ASR -- remote worker --> RW["GPU Whisper (polling job)"]
    ASR -- local --> LW["faster-whisper<br/>small CPU / large-v3-turbo GPU"]
    P1 --> S["timed snippets"]
    RW --> S
    LW --> S
    S --> B["blocks (~sentences grouped)"]
    B --> E["embeddings (bge-m3)"]
    E --> TT["TextTiling → topic boundaries<br/>(time-based fallback if no embeddings)"]
    TT --> C["chapters → parts"]
    C --> J["one JSON LLM call per chapter<br/>title + summary + part titles"]
    J --> G["TL;DR · takeaways · detailed summary"]
    G --> ST[("shelf: JSON + embeddings .npy")]
```

* **Timed text** from any source becomes a list of `Snip(text, start, end)`; noise and loops (a classic Whisper failure) are filtered out.
* **TextTiling** compares neighbouring blocks' embeddings and cuts where similarity dips, giving natural chapters and parts. If embeddings are unavailable, a time-based split is used instead.
* **One JSON call per chapter** keeps prompts short enough for small models. The guard validates the JSON.

### Ask Lumi (RAG)

```mermaid
flowchart LR
    Q["your question"] --> H{"has chat history?"}
    H -- yes --> RW["rewrite as a standalone question"]
    H -- no --> R
    RW --> R["hybrid retrieval"]
    R --> EM["embeddings (cosine)"]
    R --> BM["BM25"]
    EM --> F["reciprocal rank fusion (RRF)"]
    BM --> F
    F --> CTX["top moments → numbered SOURCES"]
    CTX --> LLM["streamed answer + [S1] citations"]
    LLM --> G["language guard"]
    G --> UI["tokens → browser (SSE)"]
```

Answers cite sources as `[S1]`, `[S2]`; the UI turns them into chips that jump to the transcript moment.

### The language guard

The Chinese-output bug is solved in `app/langguard.py` + `app/llm.py`, in layers:

1. **Prevent**: the target language is pinned in the prompt, in English *and* in the target language, with the dialect (e.g. Egyptian Arabic) when relevant.
2. **Detect**: every answer and every JSON string value is checked for CJK / wrong-script characters (`has_cjk`, `lang_ok`). Videos that really are Chinese/Japanese/Korean are allowed.
3. **Retry**: on a leak, the call is repeated with a strict follow-up instruction at temperature 0.
4. **Translate**: if it still leaks, a translate pass rewrites the text in the target language.
5. **Strip**: as a last resort, CJK characters are removed.
6. **Streaming**: a leaking stream emits a `reset` event, the UI clears the half-written answer, and the clean version is streamed in.

We tested this by injecting Chinese into about half of the fake model's replies (`FAKE_CHINESE=1`) and checking that nothing leaked into saved output.

### The remote worker (`worker/lumi_worker.py`)

A small FastAPI app that runs on the GPU box (it is embedded into the notebook by `worker/build_notebook.py`):

* **`/v1/*` and `/api/*`**: a streaming proxy to Ollama (with keep-alives for streamed requests).
* **`/asr/start`, `/asr/{id}`**: GPU Whisper as a polling job. Audio is decoded with ffmpeg (not PyAV) to avoid version clashes.
* **`/health`**: reports `lumi_worker: true`, GPU name, models, and whether ASR is available, so *Test connection* can tell you precisely what it found.
* Optional shared **password** (`PASSWORD`) checked on every request.

### Docker

```
docker-compose.yml        lumi (always) + ollama (profile "ollama", only for local options)
docker-compose.gpu.yml    optional NVIDIA override (adds CUDA libs + GPU reservation)
Dockerfile                python:3.11-slim + ffmpeg; pip deps; optional CUDA libs; healthcheck
start.sh / start.ps1      the launcher; writes .env then runs `docker compose up -d --build`
.env                      LUMI_MODE · LUMI_REMOTE_URL · LUMI_MODEL · COMPOSE_PROFILES · LUMI_UID/GID · LUMI_PORT
```

The launcher's choice is authoritative at every start (`LUMI_MODE`/`LUMI_REMOTE_URL`/`LUMI_MODEL` are applied over the saved settings); you can still change things in the app afterwards.

### UI

No framework, no build step: `app/static/index.html`, `app.css` (design tokens, pastel palette, day/night, accents), `app.js` (router, state, SSE, drawer). The mascot is inline SVG with moods that change with what Lumi is doing. Text uses `dir="auto"` so Arabic flows right-to-left automatically.

---

## Configuration reference

All optional. Lumi works with no `.env` at all (it starts in remote mode and asks for a link).

| Variable | Default | What it does |
|---|---|---|
| `LUMI_MODE` | `remote` | `remote` (any GPU you connect) or `local` (Ollama). Set by the launcher. |
| `LUMI_REMOTE_URL` | empty | The notebook / server link. Set by the launcher. |
| `LUMI_MODEL` | `qwen2.5:3b` | Local Ollama model. Set by the launcher. |
| `LUMI_EMBED_MODEL` | `bge-m3` | Embedding model (local). |
| `COMPOSE_PROFILES` | empty | `ollama` starts the Ollama container (the launcher sets it for local options). |
| `LUMI_PORT` | `8080` | Port on your computer. |
| `OLLAMA_URL` | `http://ollama:11434` | Point Lumi at an Ollama you already run. |
| `WHISPER_MODEL` | auto | Force a Whisper model (auto = `small` on CPU, `large-v3-turbo` on GPU). |
| `LUMI_UID` / `LUMI_GID` | your ids | Written by `start.sh` so `./data` stays yours. |

Persisted settings live in `./data/settings.json`; the shelf is `./data/library/`. Optional: put a browser-exported `cookies.txt` in `./data/` for private/age-restricted YouTube videos.

---

## HTTP API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health`, `/api/status` | liveness; model/download/connection state |
| GET/PUT | `/api/settings` | read / update settings |
| POST | `/api/settings/test`, `/api/settings/reset` | test a remote link; restore defaults |
| POST | `/api/jobs` | start a job (`kind=youtube\|media\|subs`) |
| GET | `/api/jobs/{id}` · POST `/api/jobs/{id}/cancel` | progress; cancel |
| GET | `/api/videos` · `/api/videos/{id}` · DELETE | the shelf |
| POST | `/api/videos/{id}/ask` · `/explain` | streamed (SSE) answers |
| POST | `/api/videos/{id}/chat/clear` | clear chat history |
| GET | `/api/videos/{id}/export.md` | Markdown export |

---

## Project structure

```
lumi/
├─ start.sh · start.ps1 · start.bat   interactive launcher (edit MODELS here)
├─ docker-compose.yml · docker-compose.gpu.yml · Dockerfile · docker-entrypoint.sh
├─ requirements.txt · .env.example
├─ app/
│  ├─ main.py          FastAPI routes, jobs, SSE, startup
│  ├─ config.py        paths, env defaults, persisted settings
│  ├─ llm.py           OpenAI-compatible client, guarded text/json/stream, model download, retries
│  ├─ langguard.py     CJK/wrong-script detection, language directives, cleanup
│  ├─ transcript.py    YouTube/ffmpeg/Whisper (local + remote), subtitle parsing
│  ├─ pipeline.py      blocks → embeddings → TextTiling → chapters → summaries
│  ├─ rag.py           hybrid retrieval + cited answers
│  ├─ store.py         the shelf (JSON + .npy on disk)
│  └─ static/          index.html · app.css · app.js · fonts · lumi_remote_gpu.ipynb
├─ worker/             lumi_worker.py (remote GPU) · build_notebook.py
├─ docs/img/           screenshots used by this README
└─ tests/              test_guard · test_e2e · test_worker · test_remote_default · ui_check · fake_llm
```

---

## Tests

All tests run against a **fake OpenAI/Ollama server** (`tests/fake_llm.py`), so they need no GPU and no model downloads.

```bash
pip install -r requirements.txt httpx playwright && playwright install chromium
python tests/test_guard.py                 # language guard unit tests
python tests/test_e2e.py                   # full API: subtitles → chapters → ask → export → cancel → deleted-data-folder
FAKE_CHINESE=1 python tests/test_e2e.py    # same, with Chinese injected into ~half of replies
python tests/test_worker.py                # remote path: proxy, streaming, password, remote ASR
python tests/test_remote_default.py        # remote-by-default, launcher env, friendly "no link" errors
python tests/ui_check.py ./shots           # headless browser walkthrough + screenshots, fails on JS errors
FAKE_NICE=1 python tests/ui_check.py docs/shots   # screenshots with realistic sample text (used for this README)
```

---

## Troubleshooting

| Problem | Fix |
|---|---|
| **"Add your GPU link"** pill / panel | Default mode is remote. Paste your notebook link, or restart with `./start.sh` and pick a local model. |
| **`permission denied` talking to Docker** (Linux) | `sudo usermod -aG docker $USER && newgrp docker`, or `sudo ./start.sh`. |
| **`./data isn't writable`** | An old run made it root-owned: `sudo chown -R $USER:$(id -gn) data`. |
| **Build fails at `pip install`** | Usually Docker's network/DNS. Try `docker build --network=host .`; if that works, set `{"dns":["8.8.8.8","1.1.1.1"]}` in `/etc/docker/daemon.json` and restart Docker. |
| **Remote: HTTP 524 / "didn't answer in time"** | Cloudflare dropped a silent connection. Use the latest notebook (keep-alives), check the notebook is still running, and retry (Lumi already retries). |
| **Remote: "can't reach"** | The Kaggle/Colab session ended. Run the notebook again and paste the new link. |
| **Remote: `open() got an unexpected keyword argument…`** | Old notebook (old `av` package). Re-upload the latest `lumi_remote_gpu.ipynb`. |
| **"That file has no sound track"** | The video has no audio stream (some downloaders save video-only files). Download it again with audio, or upload subtitles. |
| **YouTube: 429 / "Broken pipe" / "Sign in"** | YouTube is rate-limiting or blocking your IP. Download the video and upload the file, or put a `cookies.txt` in `./data/`, or wait and retry. |
| **"Lumi is still waking up"** | A local model is downloading; watch the pill at the top. |
| **Slow on CPU** | A 3B model on CPU takes minutes per hour of video. Subtitles are much faster; or use a remote GPU. |
| **Answers in the wrong language** | Pick the language on the home screen instead of Auto, and prefer a model ≥3B. |

---

## Known limits

* Small local models (≤1B) are weak at Arabic and at strict JSON. Prefer ≥3B, or a remote GPU.
* Free Kaggle/Colab sessions end; you re-run the notebook and paste a new link.
* YouTube downloading depends on YouTube not blocking your IP; uploading the file always works.
* The UI text itself is English (video content and answers can be Arabic).
* `start.ps1`/`start.bat` (Windows) are written to mirror `start.sh` but were not run on a real Windows machine while developing.

---

## License

[MIT](LICENSE) © 2026 Hossam Elden Mohamed Ahmed
