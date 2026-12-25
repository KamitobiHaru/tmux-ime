#!/usr/bin/env python3
"""Build the offline SQLite pinyin dictionary for tmux-pinyin-bar.

Inputs (all local, no network):
  assets/base_dict.txt        MIT (jinxinkingG/tmux-tty-ime), 65k simplified pinyin entries
  assets/luna_pinyin.dict.yaml Rime luna pinyin word->pinyin table
  assets/essay.txt             Rime word frequency table

Output:
  data/dict.db                dict(pinyin, syllables, word, weight)
                              initials(initials, word, weight) + user_freq(word, pinyin, count)
"""
import os
import re
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
DB_PATH = os.path.join(ROOT, "data", "dict.db")
PY_RE = re.compile(r"^[a-z' ]+$")


def norm_pinyin(raw: str) -> str:
    return re.sub(r"[^a-z]", "", raw.lower())


def norm_syllables(raw: str) -> str:
    """Keep explicit syllable boundaries as apostrophes, e.g. 'xi an' -> "xi'an"."""
    return re.sub(r"[^a-z]+", "'", raw.lower()).strip("'")


def to_initials(syllables: str) -> str:
    """Syllable-initial abbreviation, e.g. "ni'hao" -> "nh"."""
    return "".join(s[0] for s in syllables.split("'") if s)


def load_essay():
    freq = {}
    path = os.path.join(ASSETS, "essay.txt")
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 2:
                try:
                    freq[parts[0]] = int(parts[1])
                except ValueError:
                    pass
    return freq


def iter_dict_entries():
    """Yield (pinyin, word, weight) from all local sources."""
    base = os.path.join(ASSETS, "base_dict.txt")
    with open(base, encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or line in ("---", "..."):
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            # Rime format: word <TAB> pinyin <TAB> weight
            word, py_raw = parts[0], parts[1]
            try:
                weight = int(parts[2]) if len(parts) >= 3 else 100
            except ValueError:
                weight = 100
            py = norm_pinyin(py_raw)
            if py and word:
                yield py, norm_syllables(py_raw), word, weight

    essay = load_essay()
    luna = os.path.join(ASSETS, "luna_pinyin.dict.yaml")
    with open(luna, encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or line in ("---", "..."):
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                parts = line.split()
            if len(parts) < 2:
                continue
            if PY_RE.match(parts[0].strip().lower()) and not PY_RE.match(parts[1].strip().lower()):
                py_raw, word = parts[0], parts[1]
            elif PY_RE.match(parts[1].strip().lower()) and not PY_RE.match(parts[0].strip().lower()):
                word, py_raw = parts[0], parts[1]
            else:
                continue
            py = norm_pinyin(py_raw)
            if not py or not word:
                continue
            # Luna supplement: weighted by corpus frequency, discounted so simplified base wins ties
            weight = int(essay.get(word, 0) * 0.4)
            yield py, norm_syllables(py_raw), word, weight


def main():
    start = time.time()
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    tmp_db = DB_PATH + ".tmp"
    if os.path.exists(tmp_db):
        os.remove(tmp_db)

    conn = sqlite3.connect(tmp_db)
    cur = conn.cursor()
    cur.execute("PRAGMA synchronous = OFF;")
    cur.execute("PRAGMA journal_mode = MEMORY;")
    cur.execute("PRAGMA cache_size = 100000;")
    cur.execute("CREATE TABLE dict (pinyin TEXT NOT NULL, syllables TEXT NOT NULL, word TEXT NOT NULL, weight INTEGER NOT NULL);")
    cur.execute("CREATE TABLE initials (initials TEXT NOT NULL, word TEXT NOT NULL, weight INTEGER NOT NULL);")
    cur.execute("CREATE TABLE user_freq (word TEXT NOT NULL, pinyin TEXT NOT NULL, count INTEGER NOT NULL, PRIMARY KEY(word, pinyin));")

    # Deduplicate by (pinyin, word), keeping the highest weight; limits DB size.
    best = {}
    for py, syl, word, weight in iter_dict_entries():
        key = (py, syl, word)
        if weight > best.get(key, -1):
            best[key] = weight

    rows = [(py, syl, word, w) for (py, syl, word), w in best.items()]
    cur.executemany("INSERT INTO dict (pinyin, syllables, word, weight) VALUES (?, ?, ?, ?);", rows)
    cur.execute("CREATE INDEX idx_pinyin_weight ON dict(pinyin, weight DESC);")
    cur.execute("CREATE INDEX idx_syllables_weight ON dict(syllables, weight DESC);")
    ini_rows = []
    for _, syl, word, w in rows:
        ini = to_initials(syl)
        if len(ini) >= 2:
            ini_rows.append((ini, word, w))
    cur.executemany("INSERT INTO initials (initials, word, weight) VALUES (?, ?, ?);", ini_rows)
    cur.execute("CREATE INDEX idx_initials_weight ON initials(initials, weight DESC);")
    conn.commit()
    conn.execute("VACUUM;")
    conn.close()
    os.replace(tmp_db, DB_PATH)
    print(f"Built {DB_PATH}: {len(rows)} dict, {len(ini_rows)} initials in {time.time() - start:.2f}s ({os.path.getsize(DB_PATH)} bytes)")


if __name__ == "__main__":
    sys.exit(main())
