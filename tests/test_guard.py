"""Unit tests for the language guard (no server needed).  Run: python -m pytest -q  or  python tests/test_guard.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import langguard as lg  # noqa: E402


def test_detects_cjk():
    assert lg.has_cjk("هذا نص عربي 这是中文")
    assert lg.has_cjk("Hello，world")          # fullwidth comma counts as a leak too
    assert not lg.has_cjk("مرحبا بالعالم hello world")


def test_lang_ok_arabic():
    assert lg.lang_ok("الفيديو بيشرح فكرة بسيطة جدا عن البرمجة والذكاء الاصطناعي", "ar")
    assert not lg.lang_ok("This video explains a very simple idea about programming and AI.", "ar")
    assert not lg.lang_ok("الفيديو بيشرح فكرة 这是", "ar")
    assert lg.lang_ok("الفيديو عن Python و Docker و الـ API بتاعتهم وده مهم جدا للمبرمجين", "ar")


def test_lang_ok_english_and_cjk_videos():
    assert lg.lang_ok("This is a normal English answer with enough letters in it.", "en")
    assert not lg.lang_ok("This is English 但是有中文", "en")
    assert lg.lang_ok("这是中文视频的摘要", "zh")       # Chinese videos may produce Chinese


def test_strip_and_json():
    assert lg.strip_cjk("نص 这是 جميل") == "نص جميل"
    obj = {"a": "ok", "b": ["x", "y 这"]}
    assert not lg.json_ok(obj, "en")
    assert lg.json_ok(lg.map_strings(obj, lg.strip_cjk), "en")


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
