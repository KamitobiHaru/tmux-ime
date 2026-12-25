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


def render_preedit(active, raw="", tail="", cw=80):
    tag = ("#[bg=%s,fg=%s,bold] 中 " % (TAG_BG, TAG_FG)) if active else \
          ("#[bg=%s,fg=%s,bold] En " % (TAG_BG, TAG_FG))
    if not active or not raw:
        body = ""
    elif tail:
        head = esc(raw[:-len(tail)])
        body = "#[fg=%s,bold]%s#[fg=%s]%s" % (PREEDIT_FG, head, TAIL_FG, esc(tail))
    else:
        body = "#[fg=%s,bold]%s" % (PREEDIT_FG, esc(raw))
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
