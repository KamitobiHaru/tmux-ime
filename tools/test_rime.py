#!/usr/bin/env python3
"""Engine-level checks for the librime kernel (no tmux needed).

Run: python3 tools/test_rime.py
Re-execs itself under a Python that can load librime if needed.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin")
if BIN not in sys.path:
    sys.path.insert(0, BIN)


def ensure_loader_python():
    libdir = os.path.join(ROOT, "data", "lib")
    if os.path.isdir(libdir):
        os.environ.setdefault("IME_BAR_LIB_DIR", libdir)
        ld = os.environ.get("LD_LIBRARY_PATH", "")
        if libdir not in ld.split(":"):
            os.environ["LD_LIBRARY_PATH"] = libdir + ((":" + ld) if ld else "")
    if os.environ.get("IME_BAR_TEST_REEXEC") == "1":
        return
    py = subprocess.check_output(
        [os.path.join(ROOT, "bin", "ime_python.sh")], text=True).strip()
    if os.path.realpath(py) != os.path.realpath(sys.executable):
        os.environ["IME_BAR_TEST_REEXEC"] = "1"
        os.execv(py, [py, os.path.abspath(__file__)] + sys.argv[1:])


ensure_loader_python()
from ime_rime import RimeEngine  # noqa: E402

KEY_BACKSPACE = 0xFF08
KEY_APOSTROPHE = ord("'")


def feed(engine, text):
    for ch in text:
        engine.process_key(KEY_APOSTROPHE if ch == "'" else ord(ch))


def cands(engine, n=9):
    return engine.candidates(n)


def check(cond, msg):
    print(("PASS: " if cond else "FAIL: ") + msg)
    return cond


def main():
    user = tempfile.mkdtemp(prefix="imebar-rime-engine-")
    ok = True
    engine = None
    try:
        engine = RimeEngine(os.path.join(ROOT, "assets", "rime"), user)
        print("librime", engine.version())

        cases = [
            ("kanyixiazhegemulu", "看一下这个目录"),
            ("kanyixiazhegemul", "看一下这个目录"),
            ("kanyixiazhege", "看一下这个"),
            ("zhonghuarenmingongheguo", "中华人民共和国"),
            ("jintianshige", "今天是个"),
            ("nihao", "你好"),
            ("xian", "先"),
            ("xi'an", "西安"),
        ]
        for text, want in cases:
            engine.clear()
            feed(engine, text)
            got = cands(engine)
            ok &= check(bool(got) and got[0] == want,
                        "%s -> first candidate %s (got %s)" %
                        (text, want, got[:3]))

        engine.clear()
        feed(engine, "kanyixiazhegemulu")
        got = cands(engine, 20)
        ok &= check("论坛" not in got and "路" not in got and "乱" not in got,
                    "long input has no last-syllable (lu) candidates")
        ok &= check("看一下" in got, "prefix candidate 看一下 is present after the sentence")

        engine.clear()
        feed(engine, "nh")
        got = cands(engine)
        ok &= check("你好" in got and "你会" in got, "initials nh yields 你好/你会")

        engine.clear()
        feed(engine, "xa")
        ok &= check("西安" in cands(engine), "initials xa includes 西安")

        # Prefix selection: remaining input stays in the composition.
        engine.clear()
        feed(engine, "kanyixiazhegemulu")
        ok_select, _ = engine.select(1)  # 看一下
        preedit, _prev, _clen, _cpos = engine.context_info()
        ok &= check(ok_select and "看一下" in preedit and "zhe" in preedit,
                    "selecting prefix candidate leaves remaining pinyin (%r)" % preedit)
        rest = cands(engine)
        ok &= check(bool(rest) and rest[0] == "这个目录",
                    "remaining pinyin offers 这个目录 (got %s)" % rest[:3])
        ok_select, _ = engine.select(0)
        engine.commit_composition()
        committed = engine.get_commit()
        ok &= check(ok_select and committed == "看一下这个目录",
                    "finishing prefix flow commits 看一下这个目录 (got %r)" % committed)

        # Candidate spelling-hint comments used for syllable spacing.
        engine.clear()
        feed(engine, "xian")
        details = engine.candidates_detailed(20)
        by_text = {text: comment for text, comment in details}
        ok &= check(details and details[0] == ("先", "xian"),
                    "先 carries spelling comment xian (got %r)" % details[:2])
        ok &= check(by_text.get("西安") == "xi an",
                    "西安 carries spelling comment xi an (got %r)" % by_text.get("西安"))
        engine.clear()
        feed(engine, "nh")
        by_text = {text: comment for text, comment in engine.candidates_detailed(20)}
        ok &= check(by_text.get("你好") == "ni hao",
                    "abbreviation nh candidate 你好 carries ni hao (got %r)" % by_text.get("你好"))
        engine.clear()
        feed(engine, "zhonghuarenmingongheguoshimianqidang")
        details = engine.candidates_detailed(5)
        ok &= check(bool(details) and
                    details[0][1] == "zhong hua ren min gong he guo shi mian qi dang",
                    "long sentence comment covers more than 8 syllables (got %r)" % details[:1])

        # Character-level caret editing exposed through the shim.
        engine.clear()
        feed(engine, "nihao")
        engine.set_caret_pos(2)
        ok &= check(engine.get_caret_pos() == 2, "set_caret_pos moves caret into pinyin")
        engine.process_key(ord("x"))
        ok &= check(engine.input() == "nixhao" and engine.get_caret_pos() == 3,
                    "typing at mid-pinyin caret inserts there (got %r, caret %d)" %
                    (engine.input(), engine.get_caret_pos()))
        engine.process_key(KEY_BACKSPACE)
        ok &= check(engine.input() == "nihao" and engine.get_caret_pos() == 2,
                    "backspace at mid-pinyin caret deletes before caret (got %r, caret %d)" %
                    (engine.input(), engine.get_caret_pos()))

        # Per-key kernel latency.
        engine.clear()
        t0 = time.perf_counter()
        feed(engine, "kanyixiazhegemulu")
        elapsed = (time.perf_counter() - t0) * 1000.0
        print("BENCH: librime process_key total %.2f ms (%.2f ms/key)" %
              (elapsed, elapsed / 17.0))
        ok &= check(elapsed / 17.0 < 20.0, "librime key processing is fast")
    finally:
        if engine is not None:
            engine.close()
        shutil.rmtree(user, ignore_errors=True)
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
