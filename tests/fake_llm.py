"""
A fake OpenAI/Ollama-compatible server for testing Lumi without a real model.

  FAKE_CHINESE=1   the first answer to every request leaks Chinese (like Qwen-3B does); a retry
                   that contains the "previous answer contained characters..." nudge comes back clean.
"""
import hashlib
import json
import os
import re
import time

import numpy as np
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
LEAK = os.environ.get("FAKE_CHINESE") == "1"
CALLS = {"chat": 0, "leaks": 0, "retries": 0, "embed": 0}
MODELS = ["qwen2.5:3b", "bge-m3:latest"]


@app.get("/api/tags")
def tags():
    return {"models": [{"name": m} for m in MODELS]}


@app.get("/v1/models")
def v1_models():
    return {"data": [{"id": "qwen2.5:3b"}]}


@app.get("/health")
def health():
    return {"lumi_worker": True, "ollama_up": True, "llm": "qwen2.5:7b", "embed": "bge-m3", "asr": False,
            "gpu": "Tesla T4" if os.environ.get("FAKE_NICE") else "Fake Tesla T4"}


@app.get("/stats")
def stats():
    return CALLS


def vec(text: str, dim=96):
    v = np.zeros(dim, np.float32)
    for w in re.findall(r"\w+", text.lower()):
        h = int(hashlib.md5(w.encode()).hexdigest(), 16)
        v[h % dim] += 1.0
    return v


@app.post("/v1/embeddings")
async def embeddings(req: Request):
    body = await req.json()
    inp = body["input"] if isinstance(body["input"], list) else [body["input"]]
    CALLS["embed"] += 1
    return {"data": [{"index": i, "embedding": vec(t).tolist()} for i, t in enumerate(inp)]}



# ---- FAKE_NICE=1: realistic sample text, used only to take README screenshots --------------------
NICE = os.environ.get("FAKE_NICE") == "1"
_ch = {"i": 0}
EN_CH = [("Why containers beat virtual machines", "The speaker shows how containers share the host kernel, so they start in seconds and stay small.",
          ["Isolation without a full OS", "Images and layers"], ["Containers share the kernel, VMs do not.", "Layers make images cheap to rebuild."]),
         ("Keeping data safe with volumes", "Data written inside a container disappears with it, so the talk moves important files into volumes.",
          ["Why data vanishes", "Named volumes in practice"], ["A volume outlives the container.", "Back up the volume, not the container."]),
         ("Wiring services together", "Finally Docker Compose connects the app and its database with one short file.",
          ["One file, many services", "Networks and ports"], ["Compose describes the whole stack.", "Services find each other by name."])]
AR_CH = [("ليه الحاويات أخف من الأجهزة الافتراضية", "المتحدث بيشرح إن الحاويات بتشارك نواة النظام فبتشتغل في ثواني.",
          ["العزل من غير نظام كامل", "الصور والطبقات"], ["الحاويات بتشارك النواة.", "الطبقات بتوفر وقت البناء."]),
         ("حفظ البيانات باستخدام الـ volumes", "البيانات جوه الحاوية بتضيع معاها، فبننقلها لـ volume.",
          ["ليه البيانات بتضيع", "استخدام volume عملي"], ["الـ volume بيعيش أطول من الحاوية.", "اعمل نسخة احتياطية."]),
         ("ربط الخدمات ببعض", "في الآخر Docker Compose بيربط التطبيق وقاعدة البيانات في ملف واحد.",
          ["ملف واحد لخدمات كتير", "الشبكات والبورتات"], ["Compose بيوصف المشروع كله.", "الخدمات بتلاقي بعض بالاسم."])]


def nice_json(prompt, n, arabic):
    pool = AR_CH if arabic else EN_CH
    if "emoji" in prompt:
        return json.dumps({"emoji": "🐳", "tldr": ("الفيديو بيشرح إزاي تشغّل تطبيقك في حاويات Docker من غير وجع دماغ. بيغطي العزل وحفظ البيانات وربط الخدمات."
                           if arabic else "A friendly walk-through of running apps in Docker containers. It covers isolation, keeping data safe with volumes, and wiring services together with Compose."),
                           "takeaways": ([t for c in pool for t in c[3]][:5] if True else [])}, ensure_ascii=False)
    c = pool[_ch["i"] % len(pool)]; _ch["i"] += 1
    return json.dumps({"title": c[0], "summary": c[1],
                       "parts": [{"title": c[2][i % 2], "summary": c[1]} for i in range(n)]}, ensure_ascii=False)

def answer_for(prompt: str, system: str, json_mode: bool, retry: bool) -> str:
    arabic = "Arabic ONLY" in prompt or "Arabic" in prompt and "ONLY Arabic" in prompt
    if json_mode and NICE:
        n = max(1, len(re.findall(r"\[PART \d+\]", prompt)))
        if "[PART 1]" in prompt or "emoji" in prompt:
            return nice_json(prompt, n, arabic)
    if json_mode:
        if "[PART 1]" in prompt:
            n = len(re.findall(r"\[PART \d+\]", prompt))
            t = "عنوان الفصل" if arabic else "Chapter title"
            o = {"title": t, "summary": ("ملخص قصير للفصل." if arabic else "A short chapter summary."),
                 "parts": [{"title": (f"جزء {i + 1}" if arabic else f"Part {i + 1}"),
                            "summary": ("جملة عن الجزء." if arabic else "One sentence about the part.")}
                           for i in range(n)]}
            if LEAK and not retry:
                o["summary"] += " 这是一个测试"
                CALLS["leaks"] += 1
            return json.dumps(o, ensure_ascii=False)
        if "emoji" in prompt:
            return json.dumps({"emoji": "🌸", "tldr": ("ملخص الفيديو في ثلاث جمل. الفيديو بيشرح فكرة." if arabic
                                                       else "This video explains an idea in a calm way. It has several parts."),
                               "takeaways": [("نقطة " + str(i)) if arabic else f"Takeaway {i}" for i in range(1, 6)]},
                              ensure_ascii=False)
        return "{}"
    if NICE and "SOURCES:" in prompt:
        return ("بحسب الفيديو، الحاوية بتشارك نواة النظام مع الجهاز، علشان كده بتشتغل في ثواني [S1]. والبيانات المهمة لازم تتحفظ في volume [S2]."
                if arabic else "According to the video, a container shares the host's kernel, which is why it starts in seconds [S1]. Anything important should live in a volume so it survives the container [S2].")
    if NICE and "SEGMENT TO EXPLAIN" in prompt:
        return ("الجزء ده بيوضح إن كل حاوية بتشوف نظام ملفات خاص بيها، لكن بتستخدم نفس النواة. يعني عزل خفيف وسريع."
                if arabic else "In this part the speaker explains that every container gets its own private filesystem while sharing the host's kernel. Think of it as light, fast isolation rather than a whole separate computer.")
    if NICE and "Write a detailed" in prompt:
        return ("## المقدمة\nالفيديو بيشرح Docker من الأساس.\n\n## أهم الأفكار\n- العزل بالحاويات\n- الـ volumes لحفظ البيانات\n- Compose لربط الخدمات"
                if arabic else "## Intro\nThe video explains Docker from the ground up.\n\n## Key ideas\n- Containers isolate apps without a full OS\n- Volumes keep data safe\n- Compose wires services together\n\n## Wrap-up\nStart small: one container, one volume, one Compose file.")
    if "Rewrite the follow-up" in prompt:
        return "What is the video about?"
    if "SOURCES:" in prompt:
        base = "حسب الفيديو، الفكرة الأساسية موضحة [S1]." if arabic else "According to the video, the main idea is explained [S1]."
    elif "SEGMENT TO EXPLAIN" in prompt:
        base = ("في الجزء ده بيشرح الفكرة خطوة بخطوة." if arabic else "In this part the speaker explains the idea step by step.")
    elif "Write a detailed" in prompt:
        base = ("## المقدمة\nشرح مفصل للفيديو.\n\n## الخلاصة\nنهاية الشرح." if arabic
                else "## Intro\nA detailed walk-through.\n\n## Conclusion\nThe end.")
    else:
        base = "Okay."
    if LEAK and not retry:
        CALLS["leaks"] += 1
        return base + " 这是中文内容，不应该出现。"
    return base


@app.post("/v1/chat/completions")
async def chat(req: Request):
    body = await req.json()
    msgs = body["messages"]
    prompt = "\n".join(m["content"] for m in msgs if m["role"] == "user")
    system = "\n".join(m["content"] for m in msgs if m["role"] == "system")
    retry = "previous answer contained characters" in prompt or "Rewrite the text below entirely" in prompt
    CALLS["chat"] += 1
    if os.environ.get("FAKE_DELAY"):
        time.sleep(float(os.environ["FAKE_DELAY"]))
    CALLS["retries"] += 1 if retry else 0
    out = answer_for(prompt, system, bool(body.get("response_format")), retry)
    if not body.get("stream"):
        return {"choices": [{"message": {"role": "assistant", "content": out}, "finish_reason": "stop"}]}

    def gen():
        for w in re.findall(r"\S+\s*", out):
            yield "data: " + json.dumps({"choices": [{"delta": {"content": w}}]}, ensure_ascii=False) + "\n\n"
            time.sleep(0.004)
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/pull")
async def pull(req: Request):
    def gen():
        for i in range(0, 101, 25):
            yield json.dumps({"status": "pulling abc", "total": 100, "completed": i}) + "\n"
        yield json.dumps({"status": "success"}) + "\n"
    return StreamingResponse(gen(), media_type="application/x-ndjson")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "11999")), log_level="warning")
