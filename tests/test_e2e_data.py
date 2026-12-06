import os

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


