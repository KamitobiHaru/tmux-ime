#!/usr/bin/env python3
"""Pure tmux status-line rendering helpers shared by the daemon."""
import re
import unicodedata

BAR_BG = "colour239"
BAR_FG = "colour252"
PREEDIT_FG = "colour220"
TAIL_FG = "colour214"
HINT_FG = "colour245"
TAG_BG = "colour245"
TAG_FG = "colour235"
HL_BG = "colour66"
HL_FG = "colour255"
FIX_FG = "colour245"


def esc(s):
    """Escape tmux format special characters in literal text."""
    return s.replace("#", "##")


def strip_formats(s):
    """Remove tmux #[...] style directives, leaving only visible text."""
    return re.sub(r"#\[[^\]]*\]", "", s)


def width(s):
    return sum(2 if unicodedata.east_asian_width(c) in ("F", "W") else 1 for c in s)


def lined(tag, body, cw):
    prefix = "#[align=left bg=%s,fg=%s]" % (BAR_BG, BAR_FG)
    vis = strip_formats(prefix + tag + body)
    pad = " " * max(0, cw - width(vis))
    return prefix + tag + "#[bg=%s]" % BAR_BG + body + "#[bg=%s]%s#[default]" % (BAR_BG, pad)


def segment_pinyin(raw="", comment=""):
    """Insert syllable spaces from Rime's candidate comment into raw pinyin.

    Rime's spelling hint describes the full spelling of the highlighted
    candidate (e.g. 西安 -> "xi an", 你好 -> "ni hao"), while raw is exactly
    what the user typed (possibly abbreviated/completed, with apostrophes).
    Align raw's letters to the comment's letters as a subsequence and project
    the comment's syllable boundaries back onto raw, preserving every raw
    character.  Fall back to raw unchanged if the comment does not align.
    """
    if not raw or not comment:
        return raw
    parts = [p.replace("'", "") for p in comment.split()]
    comment_letters = "".join(parts).lower()
    if len(parts) < 2 or not comment_letters:
        return raw
    raw_letter_pos = [i for i, ch in enumerate(raw) if ch.isascii() and ch.isalpha()]
    raw_letters = "".join(raw[i] for i in raw_letter_pos).lower()
    if not raw_letters:
        return raw

    # Greedy subsequence alignment: each typed letter maps to a comment letter.
    # Abbreviations skip comment letters; a candidate covering only a prefix of
    # raw leaves the remaining typed letters unsegmented.
    mapped = []
    j = 0
    for ch in raw_letters:
        k = comment_letters.find(ch, j)
        if k < 0:
            break
        mapped.append(k)
        j = k + 1
    if not mapped:
        return raw

    boundaries = set()
    pos = 0
    for part in parts[:-1]:
        pos += len(part)
        raw_boundary = sum(1 for idx in mapped if idx < pos)
        if 0 < raw_boundary < len(raw_letter_pos):
            idx = raw_letter_pos[raw_boundary]
            # An explicit apostrophe already separates these syllables.
            if idx > 0 and raw[idx - 1] == "'":
                continue
            boundaries.add(idx)

    if not boundaries:
        return raw
    out = []
    for i, ch in enumerate(raw):
        if i in boundaries:
            out.append(" ")
        out.append(ch)
    return "".join(out)


def cursor_highlight_pos(raw="", display="", caret=0):
    """Display index of the letter immediately right of caret, or -1."""
    if not raw or not display or caret is None or caret >= len(raw):
        return -1
    target = max(0, caret)
    while target < len(raw) and not (raw[target].isascii() and raw[target].isalpha()):
        target += 1
    if target >= len(raw):
        return -1
    di = 0
    for ri, ch in enumerate(raw):
        while di < len(display) and display[di] == " " and ch != " ":
            di += 1
        if ri == target:
            return di if di < len(display) else -1
        di += 1
    return -1


def render_preedit(active, text="", highlight_pos=-1, cw=80):
    tag = ("#[bg=%s,fg=%s,bold] 中 " % (TAG_BG, TAG_FG)) if active else \
          ("#[bg=%s,fg=%s,bold] En " % (TAG_BG, TAG_FG))
    if not active or not text:
        body = ""
    elif 0 <= highlight_pos < len(text):
        before = text[:highlight_pos]
        cur = text[highlight_pos]
        after = text[highlight_pos + 1:]
        body = ("#[fg=%s,bold]%s"
                "#[bg=%s,fg=%s,bold]%s"
                "#[bg=%s,fg=%s,bold]%s" %
                (PREEDIT_FG, esc(before),
                 PREEDIT_FG, BAR_BG, esc(cur),
                 BAR_BG, PREEDIT_FG, esc(after)))
    else:
        body = "#[fg=%s,bold]%s" % (PREEDIT_FG, esc(text))
    return lined(tag, body, cw)


def render_candidates(active, raw="", pool=None, hl=0, page_start=0, cw=80):
    """Return (status_format[1] string, page_start)."""
    tag = "#[bg=%s] " % BAR_BG
    pool = pool or []
    if not active or not raw:
        return lined(tag, "", cw), page_start

    body = ""
    if pool:
        avail = cw - width(strip_formats(tag))
        start = max(0, page_start)
        visible = []
        used = 0
        while True:
            visible = []
            used = 0
            for idx in range(start, len(pool)):
                if len(visible) >= 9:
                    break
                label = " %d.%s " % (len(visible) + 1, pool[idx][0])
                need = width(label)
                if visible and used + need > avail:
                    break
                visible.append((idx, label))
                used += need
            if not visible:
                break
            if hl < start:
                start = max(0, hl)
                continue
            if hl >= start + len(visible):
                start = hl - len(visible) + 1
                continue
            break
        page_start = start
        for idx, label in visible:
            if idx == hl:
                body += "#[bg=%s,fg=%s,bold]%s#[bg=%s]" % (HL_BG, HL_FG, esc(label), BAR_BG)
            elif pool[idx][2]:
                body += "#[fg=%s]%s" % (FIX_FG, esc(label))
            else:
                body += "#[fg=%s]%s" % (BAR_FG, esc(label))
        if len(pool) > page_start + len(visible) and used + width(" (+)") <= avail:
            body += "#[fg=%s] (+)" % HINT_FG
    else:
        body = "#[fg=%s](无候选) " % HINT_FG
    return lined(tag, body, cw), page_start
