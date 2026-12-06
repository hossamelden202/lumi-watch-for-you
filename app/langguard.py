"""
langguard.py - keeps the model's output in the language we asked for.

Why this exists: small Qwen models (the old backend used Qwen2.5-3B) love to slip into
Chinese in the middle of an Arabic/English answer. We (1) pin the language in the prompt in
BOTH English and the target language, (2) detect any CJK / wrong-script output, and
(3) retry with a stricter prompt, then a translate pass, then strip as the very last resort.
"""
import re
from typing import Any, Dict, Optional

# Han, kana, hangul, CJK punctuation, fullwidth forms.
CJK_RE = re.compile(
    "[⺀-⿟　-〿぀-ヿ㄀-ㄯ㆐-ㇿ"
    "㐀-䶿一-鿿가-힯豈-﫿＀-￯]"
)
AR_RE = re.compile("[؀-ۿݐ-ݿࢠ-ࣿ]")
LATIN_RE = re.compile("[A-Za-z]")
AR_DIAC_RE = re.compile("[ؗ-ًؚ-ْـ]")

CJK_LANGS = {"zh", "ja", "ko", "yue"}

LANG_NAMES = {"ar": "Arabic", "en": "English", "fr": "French", "es": "Spanish", "de": "German",
              "tr": "Turkish", "it": "Italian", "pt": "Portuguese", "ru": "Russian", "hi": "Hindi",
              "ur": "Urdu", "fa": "Persian", "id": "Indonesian", "nl": "Dutch"}

# A reminder written in the target language itself is much stronger for small models.
NATIVE_REMINDER = {
    "ar": "مهم جدًا: اكتب الرد بالكامل باللغة العربية فقط. ممنوع استخدام أي حرف صيني أو ياباني أو كوري.",
    "ar-eg": "مهم جدًا: اكتب الرد كله بالعربية (بالمصري البسيط) بس. ممنوع أي حرف صيني أو ياباني أو كوري.",
    "en": "Very important: write the whole answer in English only. Never use Chinese, Japanese or Korean characters.",
}


def has_cjk(text: str) -> bool:
    return bool(text) and CJK_RE.search(text) is not None


def script_stats(text: str) -> Dict[str, int]:
    return {"cjk": len(CJK_RE.findall(text)), "ar": len(AR_RE.findall(text)),
            "latin": len(LATIN_RE.findall(text))}


def lang_ok(text: str, lang: Optional[str]) -> bool:
    """True when `text` is acceptable for the target language code ('ar', 'en', other, None)."""
    if not text:
        return True
    base = (lang or "").split("-")[0].lower()
    if base in CJK_LANGS:
        return True
    s = script_stats(text)
    if s["cjk"]:
        return False
    letters = s["ar"] + s["latin"]
    if letters < 25:          # too short to judge
        return True
    if base == "ar":
        return s["ar"] / letters >= 0.45
    if base == "en":
        return s["ar"] / letters <= 0.2
    return True


def strip_cjk(text: str) -> str:
    """Last resort: drop every CJK char and tidy what is left."""
    text = CJK_RE.sub(" ", text or "")
    text = re.sub(r"\(\s*\)|\[\s*\]|（\s*）", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r" +([,.;:!?؟،])", r"\1", text)
    return text.strip()


def walk_strings(obj: Any):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from walk_strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk_strings(v)


def json_ok(obj: Any, lang: Optional[str]) -> bool:
    return all(lang_ok(s, lang) for s in walk_strings(obj))


def map_strings(obj: Any, fn):
    if isinstance(obj, str):
        return fn(obj)
    if isinstance(obj, dict):
        return {k: map_strings(v, fn) for k, v in obj.items()}
    if isinstance(obj, list):
        return [map_strings(v, fn) for v in obj]
    return obj


def lang_name(lang: Optional[str]) -> str:
    base = (lang or "en").split("-")[0].lower()
    return LANG_NAMES.get(base, "the same language as the transcript")


def directive(lang: Optional[str], dialect: Optional[str] = None) -> str:
    """Instruction block appended to the END of every prompt (recency matters for small models)."""
    base = (lang or "en").split("-")[0].lower()
    if base in CJK_LANGS:
        return f"Write in the language of the transcript ({lang})."
    if base == "ar":
        if dialect == "egyptian":
            style = ("Write in simple, friendly Egyptian Arabic (اللهجة المصرية), like a kind teacher. "
                     "Keep names and technical terms as spoken.")
        else:
            style = ("Write in simple, clear Modern Standard Arabic: easy words, short sentences. "
                     "Keep names and technical terms as spoken.")
        return f"{style}\nLanguage: Arabic ONLY. NEVER use Chinese, Japanese or Korean characters.\n" + \
            NATIVE_REMINDER["ar-eg" if dialect == "egyptian" else "ar"]
    name = lang_name(lang)
    extra = NATIVE_REMINDER["en"] if base == "en" else ""
    return f"Write ALL output in {name}. NEVER use Chinese, Japanese or Korean characters.\n{extra}".strip()


def strict_followup(lang: Optional[str], dialect: Optional[str] = None) -> str:
    base = (lang or "en").split("-")[0].lower()
    name = lang_name(lang)
    if base == "ar":
        return ("Your previous answer contained characters from the wrong language (e.g. Chinese). "
                "Answer again. Use ONLY Arabic letters (names may stay in Latin letters).\n"
                + NATIVE_REMINDER["ar-eg" if dialect == "egyptian" else "ar"])
    return (f"Your previous answer contained characters from the wrong language (e.g. Chinese). "
            f"Answer again using ONLY {name}.")


def question_language(q: str) -> str:
    s = script_stats(q)
    return "ar" if s["ar"] > s["latin"] else "en"
