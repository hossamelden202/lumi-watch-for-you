"""
pipeline.py - audio/text -> blocks -> chapters/parts -> titles + summaries.

Same idea as the old Kaggle engine (TextTiling over embeddings, one JSON call per chapter,
then global summaries), rebuilt so it runs on a 3B Ollama model, works without embeddings
(time-based fallback) and never lets the wrong language through.
"""
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, List, Optional

import numpy as np

from . import config, langguard as lg, store
from .llm import Brain, BrainError, Cancelled, STATE
from .transcript import Snip, acquire, fmt, guess_language

Progress = Callable[[str, float, str], None]     # (stage, percent 0-100, message)

STAGES = ["fetch", "listen", "chapters", "think", "wrap"]
COLORS = 6      # number of pastel card colours in the UI


# ----------------------------------------------------------------------------------------
# blocks + segmentation
# ----------------------------------------------------------------------------------------
def build_blocks(snips: List[Snip], max_chars=350, min_chars=150, gap=3.0) -> List[dict]:
    blocks, cur = [], []

    def flush():
        if cur:
            blocks.append({"start": cur[0].start, "end": cur[-1].end, "text": " ".join(x.text for x in cur)})
            cur.clear()

    for s in snips:
        if cur and s.start - cur[-1].end > gap:
            flush()
        cur.append(s)
        n = sum(len(x.text) for x in cur)
        if n >= max_chars or (n >= min_chars and re.search(r"[.!?؟。！？…]$", s.text)):
            flush()
    flush()
    return blocks


def find_boundaries(E: np.ndarray, window: int, k: float, min_len: int) -> List[int]:
    """TextTiling: cut where similarity between neighbouring windows has deep valleys."""
    n = len(E)
    if n < 2 * min_len:
        return []
    sims = []
    for i in range(1, n):
        a = E[max(0, i - window):i].mean(0)
        b = E[i:i + window].mean(0)
        sims.append(float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9)))
    sims = np.array(sims)
    depth = np.zeros_like(sims)
    for j in range(len(sims)):
        l = j
        while l > 0 and sims[l - 1] >= sims[l]:
            l -= 1
        r = j
        while r < len(sims) - 1 and sims[r + 1] >= sims[r]:
            r += 1
        depth[j] = (sims[l] - sims[j]) + (sims[r] - sims[j])
    thr = depth.mean() + k * depth.std()
    chosen = []
    for j in np.argsort(-depth):
        if depth[j] <= thr:
            break
        b = int(j) + 1
        if b < min_len or n - b < min_len:
            continue
        if all(abs(b - c) >= min_len for c in chosen):
            chosen.append(b)
    return sorted(chosen)


def even_cuts(n: int, pieces: int) -> List[int]:
    pieces = max(1, min(pieces, n))
    return [round(n * i / pieces) for i in range(1, pieces)]


def _spans(start, end, cuts):
    edges = [start] + [start + c for c in cuts] + [end]
    return [(edges[i], edges[i + 1]) for i in range(len(edges) - 1) if edges[i + 1] > edges[i]]


def segment(blocks: List[dict], E: Optional[np.ndarray]) -> List[dict]:
    n = len(blocks)
    if not n:
        raise BrainError("There was no text to work with.")
    if E is not None:
        chap_cuts = find_boundaries(E, window=6, k=0.5, min_len=max(8, n // 10))
    else:                                             # no embeddings -> evenly by time/blocks
        dur = blocks[-1]["end"] - blocks[0]["start"]
        chap_cuts = even_cuts(n, min(10, max(1, round(dur / 420)), max(1, n // 6)))
    chapters = []
    for ci, (a, b) in enumerate(_spans(0, n, chap_cuts), 1):
        if E is not None:
            part_cuts = find_boundaries(E[a:b], window=3, k=0.3, min_len=3)
        else:
            part_cuts = even_cuts(b - a, min(6, max(1, (b - a) // 4)))
        parts = []
        for pi, (pa, pb) in enumerate(_spans(a, b, part_cuts), 1):
            seg = blocks[pa:pb]
            parts.append({"id": f"{ci}.{pi}", "start": seg[0]["start"], "end": seg[-1]["end"],
                          "text": " ".join(x["text"] for x in seg), "title": "", "summary": "",
                          "b0": pa, "b1": pb})
        chapters.append({"id": str(ci), "start": blocks[a]["start"], "end": blocks[b - 1]["end"],
                         "title": "", "summary": "", "parts": parts})
    return chapters


# ----------------------------------------------------------------------------------------
# language targeting
# ----------------------------------------------------------------------------------------
def target_lang(settings: dict, video_lang: str) -> str:
    a = settings.get("answer_language", "auto")
    if a == "en":
        return "en"
    if a in ("ar", "egyptian"):
        return "ar"
    return (video_lang or "en").split("-")[0].lower()


def one_line(s, limit=160) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip().strip("\"'“”")
    return s[:limit].rstrip()


# ----------------------------------------------------------------------------------------
# chapter analysis
# ----------------------------------------------------------------------------------------
JSON_SYS = {"role": "system", "content": "You are an expert video analyst. Output valid JSON only. No markdown."}


def chapter_prompt(ch: dict, lang: str, dialect: Optional[str], part_chars=900) -> list:
    parts_txt = "\n\n".join(
        f"[PART {i + 1}] ({fmt(p['start'])}-{fmt(p['end'])})\n{p['text'][:part_chars]}"
        for i, p in enumerate(ch["parts"]))
    user = (
        "Below is one chapter of a video transcript, split into parts. The transcript is speech-recognition "
        "output and may contain mistakes; infer the intended meaning, never invent facts.\n"
        "Return ONLY a JSON object of exactly this shape:\n"
        '{"title": "chapter title, max 8 words", "summary": "2-3 sentences", '
        '"parts": [{"title": "part title, max 6 words", "summary": "one sentence"}]}\n'
        f'"parts" must contain exactly {len(ch["parts"])} items, in order. JSON keys stay in English; '
        "the VALUES are written in the target language.\n\n"
        f"{parts_txt}\n\n{lg.directive(lang, dialect)}")
    return [JSON_SYS, {"role": "user", "content": user}]


def apply_chapter(ch: dict, d):
    d = d if isinstance(d, dict) else {}
    first = ch["parts"][0]["text"] if ch["parts"] else ""
    ch["title"] = one_line(d.get("title"), 90) or " ".join(first.split()[:7]) or f"Chapter {ch['id']}"
    ch["summary"] = one_line(d.get("summary"), 600) or first[:240]
    dparts = d.get("parts") if isinstance(d.get("parts"), list) else []
    for i, p in enumerate(ch["parts"]):
        x = dparts[i] if i < len(dparts) and isinstance(dparts[i], dict) else {}
        p["title"] = one_line(x.get("title"), 90) or " ".join(p["text"].split()[:6]) or f"Part {p['id']}"
        p["summary"] = one_line(x.get("summary"), 400) or p["text"][:180]


def analyze_chapters(brain: Brain, chapters: List[dict], lang: str, P: Progress, parallel: int):
    done = [0]

    def work(ch):
        brain.cancel_check()
        want = len(ch["parts"])
        d = brain.json(chapter_prompt(ch, lang, brain.dialect), lang,
                       max_tokens=min(900, 200 + 90 * want),
                       validate=lambda o: isinstance(o, dict) and isinstance(o.get("parts", []), list))
        apply_chapter(ch, d)
        done[0] += 1
        P("think", 58 + 32 * done[0] / len(chapters), f"Reading chapter {done[0]} of {len(chapters)}...")

    P("think", 58, f"Reading chapter 1 of {len(chapters)}...")
    if parallel > 1 and len(chapters) > 1:
        with ThreadPoolExecutor(max_workers=parallel) as ex:
            list(ex.map(work, chapters))
    else:
        for ch in chapters:
            work(ch)


# ----------------------------------------------------------------------------------------
# global summaries
# ----------------------------------------------------------------------------------------
def outline(chapters: List[dict], cap=6000) -> str:
    out, used = [], 0
    for c in chapters:
        line = f"- {c['title']} ({fmt(c['start'])}-{fmt(c['end'])}): {c['summary']}"
        used += len(line)
        if used > cap:
            break
        out.append(line)
    return "\n".join(out)


def make_summaries(brain: Brain, chapters: List[dict], lang: str, P: Progress) -> dict:
    ol = outline(chapters)
    P("wrap", 91, "Writing the summary...")
    user = (f"Chapter summaries of one video:\n{ol}\n\n"
            'Return ONLY JSON: {"emoji": "ONE emoji that fits the topic", "tldr": "3-4 sentence summary", '
            '"takeaways": ["5 short key takeaways, one sentence each"]}. Do not invent facts. '
            "JSON keys stay in English; the VALUES use the target language.\n\n" + lg.directive(lang, brain.dialect))
    d = brain.json([{"role": "system", "content": "You summarize videos faithfully. Output valid JSON only."},
                    {"role": "user", "content": user}], lang, max_tokens=700,
                   validate=lambda o: isinstance(o, dict) and (o.get("tldr") or o.get("takeaways")))
    d = d if isinstance(d, dict) else {}
    tl = one_line(d.get("tldr"), 1200) or " ".join(c["summary"] for c in chapters[:2])[:600]
    tk = d.get("takeaways") if isinstance(d.get("takeaways"), list) else []
    tk = [one_line(x, 260) for x in tk if isinstance(x, (str, int, float)) and str(x).strip()][:6]
    if not tk:
        tk = [c["title"] for c in chapters[:5]]
    emoji = str(d.get("emoji") or "").strip()
    if not emoji or len(emoji) > 8 or re.search(r"[A-Za-z0-9؀-ۿ]", emoji) or lg.has_cjk(emoji):
        emoji = random.choice(["🎬", "🌸", "🌈", "📚", "🍀", "🎧", "☁️", "🍓"])

    P("wrap", 95, "Adding the details...")
    dm = [{"role": "system", "content": "You summarize videos faithfully, without inventing facts."},
          {"role": "user", "content": f"Chapter summaries of one video:\n{ol}\n\n"
                                      "Write a detailed, well organised summary in Markdown: short sections "
                                      "(## heading per section, mention time ranges like (02:10 - 05:40)), then "
                                      "a final '## Conclusion' section. Do not invent facts.\n\n"
                                      + lg.directive(lang, brain.dialect)}]
    detailed = brain.text(dm, lang, max_tokens=900, temperature=0.2)
    return {"emoji": emoji, "tldr": tl, "takeaways": tk, "detailed": detailed}


# ----------------------------------------------------------------------------------------
# the whole job
# ----------------------------------------------------------------------------------------
def wait_for_local_brain(P: Progress, cancel):
    while STATE["state"] not in ("ready",):
        cancel()
        if STATE["state"] == "error":
            raise BrainError("Lumi's brain couldn't be set up: " + STATE["message"])
        dl = STATE.get("download")
        msg = (f"Waiting for Lumi's brain to download ({dl['pct']:.0f}%)..." if dl else
               "Waiting for Lumi's brain to wake up...")
        P("chapters", 50, msg)
        time.sleep(0.5)


def run_job(src: dict, language: str, settings: dict, P: Progress, cancel) -> dict:
    t0 = time.time()
    P("fetch", 2, "Getting started...")

    def asr_progress(frac, msg):
        P("listen", 6 + 40 * max(0.0, min(1.0, frac)), msg)

    brain = Brain(settings)               # fail early and clearly if no remote GPU is connected / reachable
    brain.cancel_check = cancel
    got = acquire(src, language, int(settings.get("max_minutes") or 0), settings, asr_progress, cancel)
    snips: List[Snip] = got["snips"]
    video_lang = got["language"] or guess_language(" ".join(s.text for s in snips[:200]))

    if not brain.remote:
        wait_for_local_brain(P, cancel)

    P("chapters", 48, "Putting the words into paragraphs...")
    blocks = build_blocks(snips)
    P("chapters", 50, "Finding where the topics change...")
    E = brain.embed([b["text"] for b in blocks])
    chapters = segment(blocks, E)
    P("chapters", 57, f"Found {len(chapters)} chapters.")

    lang = target_lang(settings, video_lang)
    analyze_chapters(brain, chapters, lang, P, parallel=3 if brain.remote else 1)
    summ = make_summaries(brain, chapters, lang, P)

    P("wrap", 98, "Putting it on your shelf...")
    vid = store.new_id()
    parts = [p for c in chapters for p in c["parts"]]
    # embeddings for the RAG index: [blocks..., parts..., chapters...]
    emb = None
    if E is not None:
        extra = brain.embed([f"{p['title']}. {p['summary']}" for p in parts] +
                            [f"{c['title']}. {c['summary']}" for c in chapters])
        if extra is not None:
            emb = np.vstack([E, extra])
    for p in parts:                       # chapter/part text lives in blocks; keep the record lean
        p.pop("b0", None)
        p.pop("b1", None)
    rec = {
        "id": vid, "title": got["title"], "created": store.now(), "source_kind": src["kind"],
        "url": src.get("url", ""), "language": video_lang, "duration": float(got["duration"] or 0),
        "timed": bool(got["timed"]), "source_label": got["source"], "emoji": summ["emoji"],
        "color": random.randrange(COLORS), "tldr": summ["tldr"], "takeaways": summ["takeaways"],
        "summary_detailed": summ["detailed"], "chapters": chapters,
        "transcript": [{"start": s.start, "end": s.end, "text": s.text} for s in snips],
        "blocks": blocks, "explanations": {}, "chat": [], "has_embeddings": emb is not None,
        "made_with": {"model": brain.model, "remote": brain.remote, "seconds": round(time.time() - t0)},
    }
    store.save(rec)
    if emb is not None:
        store.save_emb(vid, emb)
    P("done", 100, "Done!")
    return rec
