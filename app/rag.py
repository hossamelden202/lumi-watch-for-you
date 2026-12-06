"""rag.py - "Ask Lumi": hybrid retrieval (embeddings + BM25) over one video, then a guarded streamed answer."""
import re
import threading
from collections import OrderedDict
from typing import Iterator, List, Optional

import numpy as np
from rank_bm25 import BM25Okapi

from . import langguard as lg, store
from .llm import Brain
from .pipeline import target_lang
from .transcript import fmt

_AR_DIAC = re.compile(r"[ؗ-ًؚ-ْـ]")
OVERVIEW = re.compile(r"summar|overview|main (point|topic|idea)|key (point|takeaway)|what('?s| is| are) (this|the) (video|about)|"
                      r"about\?*$|ملخص|لخص|خلاصة|عن ايه|عن إيه|عن ماذا|بيتكلم|موضوع|الفكرة", re.I)


def tok(t: str) -> List[str]:
    t = _AR_DIAC.sub("", t.lower())
    t = re.sub("[إأآ]", "ا", t).replace("ى", "ي").replace("ة", "ه")
    out = []
    for w in re.findall(r"\w+", t):
        if len(w) > 4 and w.startswith("ال"):
            w = w[2:]
        out.append(w)
    return out


class Index:
    """Entries = every transcript block, then every part summary, then every chapter summary."""

    def __init__(self, rec: dict):
        self.rec = rec
        blocks, self.entries = rec["blocks"], []
        parts = [(c, p) for c in rec["chapters"] for p in c["parts"]]

        def part_of(mid):
            for c, p in parts:
                if p["start"] - 0.5 <= mid <= p["end"] + 0.5:
                    return c, p
            return min(parts, key=lambda cp: min(abs(cp[1]["start"] - mid), abs(cp[1]["end"] - mid)))

        for b in blocks:
            c, p = part_of((b["start"] + b["end"]) / 2)
            hdr = f"{c['title']} > {p['title']}"
            self.entries.append(dict(kind="chunk", text=f"{hdr}: {b['text']}", raw=b["text"], start=b["start"],
                                     end=b["end"], part_id=p["id"], header=hdr))
        self.n_chunks = len(self.entries)
        for c, p in parts:
            self.entries.append(dict(kind="part", text=f"{p['title']}. {p['summary']}", raw=f"{p['title']}: {p['summary']}",
                                     start=p["start"], end=p["end"], part_id=p["id"], header=f"{c['title']} > {p['title']}"))
        for c in rec["chapters"]:
            self.entries.append(dict(kind="chapter", text=f"{c['title']}. {c['summary']}", raw=f"{c['title']}: {c['summary']}",
                                     start=c["start"], end=c["end"], part_id="", header=c["title"]))
        self.bm25 = BM25Okapi([tok(e["text"]) or ["_"] for e in self.entries])
        E = store.load_emb(rec["id"]) if rec.get("has_embeddings") else None
        self.E = E if E is not None and len(E) == len(self.entries) else None

    # ---- retrieval -------------------------------------------------------------------
    @staticmethod
    def rrf(lists, k=60):
        sc = {}
        for lst, w in lists:
            for r, i in enumerate(lst):
                sc[i] = sc.get(i, 0.0) + w / (k + r + 1)
        return sorted(sc, key=sc.get, reverse=True)

    def retrieve(self, queries: List[str], brain: Brain, pool=14) -> List[int]:
        lists = []
        qvecs = brain.embed(queries) if self.E is not None else None
        for n, q in enumerate(queries):
            w = 1.0 if n == 0 else 0.7
            s = self.bm25.get_scores(tok(q))
            lists.append(([int(i) for i in np.argsort(-s)[:30] if s[i] > 0], w))
            if qvecs is not None:
                lists.append(([int(i) for i in np.argsort(-(self.E @ qvecs[n]))[:30]], w))
        return self.rrf(lists)[:pool]

    def sources(self, order: List[int], overview: bool, top=5, window=1, max_chars=4500) -> List[dict]:
        pos, extra = set(), []
        for i in order[:top]:
            e = self.entries[i]
            if e["kind"] == "chunk":
                pos.update(range(max(0, i - window), min(self.n_chunks, i + window + 1)))
            else:
                extra.append(i)
        if overview:
            extra = [j for j, e in enumerate(self.entries) if e["kind"] == "chapter"] + extra

        def mk(run):
            es = [self.entries[j] for j in run]
            return dict(kind="chunk", start=es[0]["start"], end=es[-1]["end"],
                        header=" | ".join(dict.fromkeys(x["header"] for x in es)),
                        text=" ".join(x["raw"] for x in es), part_id=es[len(es) // 2]["part_id"])

        srcs, run = [], []
        for j in sorted(pos):
            if run and j != run[-1] + 1:
                srcs.append(mk(run))
                run = []
            run.append(j)
        if run:
            srcs.append(mk(run))
        for i in dict.fromkeys(extra):
            e = self.entries[i]
            srcs.append(dict(kind=e["kind"], start=e["start"], end=e["end"], header=e["header"] + " (summary)",
                             text=e["raw"], part_id=e["part_id"]))
        srcs.sort(key=lambda s: s["start"])
        kept, used = [], 0
        for s in srcs:
            if used >= max_chars:
                break
            s["text"] = s["text"][: max_chars - used]
            used += len(s["text"])
            kept.append(s)
        for n, s in enumerate(kept, 1):
            s["id"] = f"S{n}"
        return kept


_cache: "OrderedDict[str, Index]" = OrderedDict()
_cache_lock = threading.Lock()


def get_index(rec: dict) -> Index:
    with _cache_lock:
        idx = _cache.get(rec["id"])
        if idx is not None:
            _cache.move_to_end(rec["id"])
            return idx
    idx = Index(rec)
    with _cache_lock:
        _cache[rec["id"]] = idx
        while len(_cache) > 4:
            _cache.popitem(last=False)
    return idx


def forget(vid: str):
    with _cache_lock:
        _cache.pop(vid, None)


def ctx(srcs: List[dict]) -> str:
    return "\n\n".join(f"[{s['id']}] ({fmt(s['start'])} - {fmt(s['end'])}) {s['header']}\n{s['text']}" for s in srcs)


def answer_target(question: str, settings: dict, video_lang: str):
    a = settings.get("answer_language", "auto")
    if a == "auto":
        return lg.question_language(question)
    return target_lang(settings, video_lang)


def standalone(brain: Brain, question: str, history: List[dict], lang: str) -> str:
    """Make a follow-up question self-contained (only when there is a chat history)."""
    if not history:
        return question
    hist = "\n".join(f"User: {h['q']}\nLumi: {h['a'][:250]}" for h in history[-2:])
    try:
        out = brain.text([{"role": "system", "content": "You rewrite follow-up questions."},
                          {"role": "user", "content": f"Conversation:\n{hist}\n\nFollow-up: {question}\n\n"
                                                      "Rewrite the follow-up as ONE complete question that makes sense on "
                                                      "its own, in the same language as the follow-up. Output only the question."}],
                         lang, max_tokens=80, temperature=0.0)
        out = out.strip().split("\n")[0]
        return out if 3 < len(out) < 400 else question
    except Exception:
        return question


def ask_stream(rec: dict, question: str, settings: dict, brain: Brain) -> Iterator[dict]:
    """Yields: {"t":"status"} {"t":"sources"} {"t":"token"} {"t":"reset"} {"t":"done", "answer", "sources"}"""
    lang = answer_target(question, settings, rec["language"])
    yield {"t": "status", "v": "searching"}
    idx = get_index(rec)
    history = rec.get("chat", [])
    q2 = standalone(brain, question, history, lang)
    queries = [q2] + ([question] if q2 != question else [])
    order = idx.retrieve(queries, brain)
    srcs = idx.sources(order, overview=bool(OVERVIEW.search(question)))
    yield {"t": "sources", "sources": [{k: s[k] for k in ("id", "start", "end", "header", "text", "part_id")} for s in srcs]}
    yield {"t": "status", "v": "writing"}

    sys_ = ("You answer questions about ONE video using ONLY the numbered sources, which are excerpts of its transcript "
            "and summaries. The transcript is speech-recognition output and may contain errors; infer meaning from context. "
            "Cite the supporting source after each claim like [S2]. If the sources do not contain the answer, say so "
            "plainly instead of guessing. Never invent facts or timestamps. Be warm, clear and concise.")
    msgs = [{"role": "system", "content": sys_}]
    for h in history[-2:]:
        msgs += [{"role": "user", "content": h["q"]}, {"role": "assistant", "content": h["a"][:500]}]
    msgs.append({"role": "user", "content": f"SOURCES:\n{ctx(srcs)}\n\nQUESTION: {q2}\n\n{lg.directive(lang, brain.dialect)}"})

    buf = []
    for ev in brain.stream(msgs, lang, max_tokens=650, temperature=0.2):
        if ev["t"] == "reset":
            buf = []
        elif ev["t"] == "token":
            buf.append(ev["v"])
        yield ev
    yield {"t": "done", "answer": "".join(buf).strip(), "sources": [s["id"] for s in srcs], "src_data": srcs}


def explain_stream(rec: dict, target_id: str, settings: dict, brain: Brain) -> Iterator[dict]:
    """Deep explanation of one part ('2.3') or one chapter ('2')."""
    from .pipeline import target_lang as tl
    lang = tl(settings, rec["language"])
    parts = [p for c in rec["chapters"] for p in c["parts"]]
    if "." in target_id:
        i = next(k for k, p in enumerate(parts) if p["id"] == target_id)
        p = parts[i]
        target = f"({fmt(p['start'])}-{fmt(p['end'])}) {p['title']}\n{p['text']}"
        before = parts[i - 1]["text"][-500:] if i > 0 else ""
        after = parts[i + 1]["text"][:500] if i < len(parts) - 1 else ""
        ch = next(c for c in rec["chapters"] if c["id"] == target_id.split(".")[0])
    else:
        ch = next(c for c in rec["chapters"] if c["id"] == target_id)
        target = f"({fmt(ch['start'])}-{fmt(ch['end'])}) {ch['title']}\n" + "\n".join(x["text"] for x in ch["parts"])
        before = after = ""
    prompt = (f"VIDEO OVERVIEW:\n{rec['tldr']}\n\nCHAPTER: {ch['title']} - {ch['summary']}\n\n"
              f"TEXT BEFORE (context):\n{before}\n\nSEGMENT TO EXPLAIN:\n{target[:3500]}\n\nTEXT AFTER (context):\n{after}\n\n"
              "Explain the SEGMENT clearly: (1) what is said, step by step, (2) any concept, term or reference in simple "
              "words, (3) why it matters in the video. Stay faithful to the transcript; if you add outside knowledge, "
              "label it 'Background:'. Use short paragraphs or bullets.\n\n" + lg.directive(lang, brain.dialect))
    msgs = [{"role": "system", "content": "You are a patient, precise and friendly tutor explaining a video segment."},
            {"role": "user", "content": prompt}]
    buf = []
    for ev in brain.stream(msgs, lang, max_tokens=700, temperature=0.25):
        if ev["t"] == "reset":
            buf = []
        elif ev["t"] == "token":
            buf.append(ev["v"])
        yield ev
    yield {"t": "done", "answer": "".join(buf).strip()}
