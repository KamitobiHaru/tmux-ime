#!/usr/bin/env python3
"""Local end-to-end check for tmux-pinyin-bar on an isolated tmux socket.

Uses a pty-attached tmux client so real key bindings are exercised (send-keys
would bypass tmux key-table handling).  Starts the tmux server with -f /dev/null
so the user's ~/.tmux.conf does not load another copy of the plugin, and uses a
temporary Rime user directory so userdb learning is isolated.
Run: python3 tools/test_local.py
"""
import fcntl
import os
import pty
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unicodedata

SOCK = "imetest"
SESSION = "probe"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def tmux(*args):
    return subprocess.run(["tmux", "-L", SOCK, *args], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True).stdout.strip()


def opt(name):
    return tmux("show-options", "-gv", "@" + name)


def preedit():
    return tmux("show-options", "-gv", "status-format[0]")


def bar():
    return tmux("show-options", "-gv", "status-format[1]")


def windows_line():
    return tmux("show-options", "-gv", "status-format[2]")


def plain(s):
    return re.sub(r"#\[[^\]]*\]", "", s)


def disp_width(s):
    return sum(2 if unicodedata.east_asian_width(c) in ("F", "W") else 1 for c in s)


def pane_text():
    return tmux("capture-pane", "-p", "-t", SESSION + ":0.0")


def last_line():
    lines = pane_text().splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    return lines[-1] if lines else ""


def reset_pane():
    tmux("send-keys", "-t", SESSION + ":0.0", "-l", "clear")
    tmux("send-keys", "-t", SESSION + ":0.0", "Enter")
    time.sleep(0.4)


def check(cond, msg):
    if not cond:
        print("FAIL:", msg, "| active=", opt("ime_active"), "py=", opt("ime_pinyin"),
              "hl=", opt("ime_hl"), "page=", opt("ime_page"),
              "caret=", opt("ime_caret"), "pre=", repr(plain(preedit()).strip()),
              flush=True)
        return False
    print("PASS:", msg)
    return True


def main():
    rime_user = tempfile.mkdtemp(prefix="imebar-rime-")
    subprocess.run(["tmux", "-L", SOCK, "kill-server"], stderr=subprocess.DEVNULL)
    time.sleep(0.3)
    env = dict(os.environ, IME_BAR_RIME_USER=rime_user)
    subprocess.run(["tmux", "-f", "/dev/null", "-L", SOCK, "new-session", "-d",
                    "-s", SESSION, "-x", "80", "-y", "20", "sh"], env=env, check=True)
    subprocess.run(["tmux", "-L", SOCK, "run-shell", os.path.join(ROOT, "ime.tmux")],
                   env=env, check=True)

    # First run deploys the Rime dictionary (~4s); wait for the daemon to render.
    ready = False
    for _ in range(200):
        if opt("ime_active") == "off":
            ready = True
            break
        time.sleep(0.1)
    if not ready:
        print("FAIL: daemon did not become ready; see", opt("ime_socket") + ".log")
        subprocess.run(["tmux", "-L", SOCK, "kill-server"], stderr=subprocess.DEVNULL)
        shutil.rmtree(rime_user, ignore_errors=True)
        return 1

    # Mouse support is enabled for the Chinese-mode mouse regression below.
    tmux("set-option", "-g", "mouse", "on")
    # Pre-existing user root bindings on IME keys must survive a toggle.
    tmux("bind-key", "-T", "root", "q", 'display-message -d 0 "KEEPQ"')
    tmux("bind-key", "-T", "root", "[", 'display-message -d 0 "KEEPLBRACK"')

    master, slave = pty.openpty()
    env2 = dict(os.environ, TERM="xterm-256color")
    env2.pop("TMUX", None)
    proc = subprocess.Popen(["tmux", "-L", SOCK, "attach-session", "-t", SESSION],
                            stdin=slave, stdout=slave, stderr=subprocess.DEVNULL, env=env2,
                            close_fds=True)
    os.close(slave)

    def send(keys, delay=0.12):
        if keys.startswith("\x1b["):
            os.write(master, keys.encode("utf-8"))
            return
        for ch in keys:
            os.write(master, ch.encode("utf-8"))
            time.sleep(delay)

    ok = True
    try:
        time.sleep(1.0)
        ok &= check(tmux("show-options", "-gv", "status") == "3", "status has 3 lines")
        ok &= check("window-status-format" in windows_line(), "window tabs live on bottom line status-format[2]")
        keys = tmux("list-keys", "-T", "prefix").splitlines()
        ok &= check(any(re.match(r"bind-key\s+-T prefix i\s+display-message", ln) for ln in keys),
                    "default Ctrl+B i display-message is untouched")
        ok &= check(plain(preedit()).strip() == "En" and plain(bar()).strip() == "",
                    "English idle shows only En tag, no instruction text")
        ok &= check("bg=colour245,fg=colour235,bold] En " in preedit() and "bg=colour239" in preedit(),
                    "soft grey-blue palette on idle preedit line")

        send("\x02e")  # Ctrl+B e -> Chinese mode
        time.sleep(0.8)
        ok &= check(opt("ime_active") == "on", "Ctrl+B e enters Chinese mode")
        ok &= check(tmux("show-options", "-v", "key-table") == "root",
                    "key-table stays root in Chinese mode")
        ok &= check("key a " in tmux("list-keys", "-T", "root", "a"),
                    "Chinese mode binds the IME key list in the root table")
        root_keys = tmux("list-keys", "-T", "root")
        ok &= check(any(ln.startswith("bind-key -T root !") and "ime_key.sh" in ln
                        for ln in root_keys.splitlines()),
                    "Chinese mode binds a punctuation key in the root table")
        ok &= check(any(ln.startswith("bind-key -T root Up") and "ime_key.sh" in ln
                        for ln in root_keys.splitlines()),
                    "Chinese mode binds Up/Down in the root table")
        ok &= check("MouseDown1Pane" in root_keys,
                    "root mouse bindings are still present")
        ok &= check(plain(preedit()).strip() == "中" and plain(bar()).strip() == "",
                    "Chinese idle shows only 中 tag and blank candidate line")
        reset_pane()

        send("n")
        time.sleep(0.6)
        short_hl_col = plain(bar()).find("1.")
        send("ihao")
        time.sleep(0.8)
        ok &= check(opt("ime_pinyin") == "nihao", "pinyin accumulated: nihao")
        ok &= check(opt("ime_caret") == "5", "caret starts at end of pinyin")
        ok &= check("#[fg=colour220,bold]ni hao" in preedit(),
                    "preedit shows syllable spacing in warm yellow")
        ok &= check("bg=colour220" not in preedit(),
                    "no cursor highlight at end of pinyin")
        ok &= check("#[bg=colour66,fg=colour255,bold] 1.你好 " in bar(),
                    "highlighted candidate 你好 with soft-cyan high-contrast block")
        ok &= check("bg=colour239" in preedit() and "bg=colour239" in bar(),
                    "both input lines use colour239, not tmux green or near-black")
        long_hl_col = plain(bar()).find("1.")
        ok &= check(short_hl_col == long_hl_col, "candidate start column stays fixed as pinyin grows (%d == %d)"
                    % (short_hl_col, long_hl_col))

        send("1")
        time.sleep(0.6)
        ok &= check("你好" in pane_text(), "digit 1 commits 你好 to pane")
        ok &= check(opt("ime_pinyin") == "", "pinyin cleared after commit")
        ok &= check(opt("ime_active") == "on", "still in Chinese mode after commit")

        send("\x7f")  # Backspace with empty pinyin -> delete one character in pane
        time.sleep(0.5)
        ok &= check("你" in last_line() and "你好" not in last_line(),
                    "Backspace after commit deletes one hanzi (好)")
        ok &= check(opt("ime_pinyin") == "", "Backspace does not restore pinyin")

        send("\r")  # Enter with empty pinyin -> pass through to shell
        time.sleep(0.5)
        ok &= check("not found" in pane_text(), "Enter after commit reaches shell and executes line")

        reset_pane()
        send("shijie")
        time.sleep(0.8)
        ok &= check(opt("ime_pinyin") == "shijie", "pinyin accumulated: shijie")
        send(" ")  # Space commits highlighted candidate
        time.sleep(0.6)
        ok &= check("世界" in pane_text(), "Space commits highlighted 世界")
        send("\x7f")
        time.sleep(0.5)
        ok &= check("世" in last_line() and "世界" not in last_line(),
                    "Backspace deletes one hanzi (界), not whole word")
        ok &= check(opt("ime_pinyin") == "", "pinyin stays empty after undo-free Backspace")

        send(" ")  # Space with empty pinyin -> literal space
        time.sleep(0.4)
        send("7")  # Digit with empty pinyin -> literal digit
        time.sleep(0.4)
        ok &= check(re.search(r"世\s+7", pane_text()) is not None,
                    "Space and Digit with empty pinyin pass through")
        send("\x1b[D")  # Left arrow with empty pinyin -> passes through
        time.sleep(0.4)
        ok &= check("^[[D" in pane_text() and opt("ime_pinyin") == "",
                    "Left arrow with empty pinyin passes through to pane")
        send("\x1b[A")  # Up arrow with empty pinyin -> passes through
        time.sleep(0.4)
        ok &= check("^[[A" in pane_text() and opt("ime_pinyin") == "",
                    "Up arrow with empty pinyin passes through to pane")
        send("N")  # Shift+letter stays in pinyin buffer as lowercase, never leaks
        time.sleep(0.4)
        ok &= check(opt("ime_pinyin") == "n", "Shift+letter enters pinyin as lowercase")
        send("\x1b")
        time.sleep(0.4)
        ok &= check(opt("ime_pinyin") == "", "Escape cancels composition")
        send("nih")
        time.sleep(0.5)
        send("\x7f")
        time.sleep(0.5)
        ok &= check(opt("ime_pinyin") == "ni", "Backspace edits composition")
        send("\x1b")
        time.sleep(0.4)

        send("\x02e")  # Ctrl+B e -> English mode
        time.sleep(0.8)
        ok &= check(opt("ime_active") == "off", "Ctrl+B e returns to English mode")
        ok &= check(tmux("show-options", "-v", "key-table") == "root", "key-table back to root")
        ok &= check(tmux("list-keys", "-T", "root", "a") == "" and
                    tmux("list-keys", "-T", "root", "Space") == "",
                    "IME root bindings removed after returning to English mode")
        ok &= check("KEEPQ" in tmux("list-keys", "-T", "root", "q"),
                    "pre-existing root binding restored after Chinese mode")
        ok &= check("KEEPLBRACK" in tmux("list-keys", "-T", "root", "["),
                    "pre-existing root punctuation binding restored after Chinese mode")
        tmux("unbind-key", "-T", "root", "q")
        tmux("unbind-key", "-T", "root", "[")

        reset_pane()
        send("echo ok\r")
        time.sleep(0.6)
        ok &= check("ok" in pane_text(), "English shell input works in root table")

        # Syllable-initial abbreviations and explicit separator
        send("\x02e")
        time.sleep(0.6)
        send("nh")
        time.sleep(0.6)
        ok &= check("你好" in plain(bar()) and "你会" in plain(bar()),
                    "initials nh yields Rime candidates (你好/你会)")
        send("\x1b")
        time.sleep(0.4)
        send("xa")
        time.sleep(0.6)
        ok &= check("西安" in plain(bar()), "initials xa includes 西安")
        send("\x1b")
        time.sleep(0.4)
        send("xian")
        time.sleep(0.6)
        ok &= check("#[bg=colour66,fg=colour255,bold] 1.先 " in bar(), "xian highlights 先 first")
        send("\x1b")
        time.sleep(0.4)
        reset_pane()
        send("xi'an")
        time.sleep(0.7)
        ok &= check("#[fg=colour220,bold]xi'an" in preedit(), "explicit apostrophe shown in preedit")
        ok &= check("#[bg=colour66,fg=colour255,bold] 1.西安 " in bar(), "xi'an highlights 西安 first")
        ok &= check("'" not in pane_text(), "separator never leaks into pane")
        send("1")
        time.sleep(0.5)
        ok &= check("西安" in pane_text(), "digit 1 commits 西安 after explicit separator")
        reset_pane()

        # Enter with pinyin drops Latin letters only (no newline, no command)
        before = len([ln for ln in pane_text().splitlines() if ln.strip()])
        send("subagent")
        time.sleep(0.8)
        send("\r")
        time.sleep(0.5)
        after = len([ln for ln in pane_text().splitlines() if ln.strip()])
        ok &= check(last_line().endswith("subagent"), "Enter with pinyin drops Latin letters into pane")
        ok &= check(after == before, "Enter with pinyin adds no newline or shell output")
        ok &= check(opt("ime_pinyin") == "" and opt("ime_active") == "on",
                    "Enter with pinyin clears buffer but stays in Chinese mode")

        # Chinese-mode fullwidth punctuation (idle), quote alternation, and
        # unlisted punctuation passthrough.
        tmux("send-keys", "-t", SESSION + ":0.0", "C-c")
        time.sleep(0.3)
        send("!$^()_\\[];:,<.>?")
        time.sleep(0.6)
        ok &= check("！￥……（）——、【】；：，《。》？" in last_line(),
                    "idle punctuation maps to fullwidth (got %r)" % last_line())
        tmux("send-keys", "-t", SESSION + ":0.0", "C-c")
        time.sleep(0.3)
        send('""')
        send("''")
        time.sleep(0.5)
        ok &= check("“”‘’" in last_line(),
                    "quotes alternate open/close in Chinese mode (got %r)" % last_line())
        tmux("send-keys", "-t", SESSION + ":0.0", "C-c")
        time.sleep(0.3)
        send("/@~")
        time.sleep(0.4)
        ok &= check("/@~" in last_line(), "unlisted punctuation still passes through as ASCII")
        tmux("send-keys", "-t", SESSION + ":0.0", "C-c")
        time.sleep(0.3)

        # Punctuation while composing commits the text before the punctuation.
        send("nihao")
        time.sleep(0.7)
        send(",")
        time.sleep(0.6)
        ok &= check("你好，" in pane_text(), "comma commits highlighted 你好 and appends ，")
        ok &= check(opt("ime_pinyin") == "" and opt("ime_active") == "on",
                    "composition clears after composing punctuation")
        tmux("send-keys", "-t", SESSION + ":0.0", "C-c")
        time.sleep(0.3)

        # Esc: cancels composition when composing, passes through when idle.
        reset_pane()
        before = pane_text()
        send("nihao")
        time.sleep(0.7)
        send("\x1b")
        time.sleep(0.4)
        ok &= check(opt("ime_pinyin") == "" and "^[" not in pane_text(),
                    "Escape cancels composition without reaching the pane")
        tmux("send-keys", "-t", SESSION + ":0.0", "-l", "abc")
        time.sleep(0.2)
        send("\x1b")
        time.sleep(0.4)
        ok &= check("abc^[" in last_line() and opt("ime_pinyin") == "",
                    "Escape with empty pinyin passes through to the focused pane")
        tmux("send-keys", "-t", SESSION + ":0.0", "C-c")
        time.sleep(0.3)

        # Esc idle inside a split uses the focused pane; test is done in the
        # split section below.

        # Many window tabs: bottom window line stays intact, input lines unaffected
        for i in range(1, 18):
            tmux("new-window", "-t", SESSION, "-d", "sh")
        tmux("select-window", "-t", SESSION + ":0")
        send("nihao")
        time.sleep(0.8)
        ok &= check("#[bg=colour66,fg=colour255,bold] 1.你好 " in bar(), "candidate line unaffected by 18 window tabs")
        ok &= check("window-status-format" in windows_line(), "window tabs still on status-format[2]")

        # Highlight movement (Up/Down), syllable segmentation, and pagination
        send("\x1b")  # composing nihao -> cancel it (not an idle Esc)
        time.sleep(0.4)
        send("xian")
        time.sleep(0.6)
        # Userdb learning from earlier commits may reorder candidates, so find
        # the indices of 西安/先 in the visible candidate list dynamically.
        bar_plain = plain(bar())
        m_xi = re.search(r"(\d)\.西安", bar_plain)
        m_xian = re.search(r"(\d)\.先", bar_plain)
        xi_idx = int(m_xi.group(1)) - 1 if m_xi else -1
        xian_idx = int(m_xian.group(1)) - 1 if m_xian else -1
        ok &= check(xi_idx >= 0 and xian_idx >= 0,
                    "xian shows both 先 and 西安 in the visible page")
        for _ in range(xi_idx):
            send("\x1b[B")  # Down
            time.sleep(0.18)
        time.sleep(0.4)
        ok &= check(opt("ime_hl") == str(xi_idx),
                    "Down moves highlight to candidate 西安")
        ok &= check(plain(preedit()).strip() == "中 xi an",
                    "pinyin segmentation follows highlighted 西安 -> xi an")
        if xi_idx > 0:
            send("\x1b[A")  # Up one candidate
            time.sleep(0.4)
            ok &= check(opt("ime_hl") == str(xi_idx - 1),
                        "Up moves highlight back one candidate")
            send("\x1b[B")  # Down back to 西安
            time.sleep(0.4)
        for _ in range(abs(xian_idx - xi_idx)):
            send("\x1b[B" if xian_idx > xi_idx else "\x1b[A")
            time.sleep(0.18)
        time.sleep(0.4)
        ok &= check(opt("ime_hl") == str(xian_idx) and
                    plain(preedit()).strip() == "中 xian",
                    "highlighting 先 shows unsegmented xian")
        send("=")
        time.sleep(0.5)
        ok &= check(int(opt("ime_page") or 0) > 0, "= advances candidate page")
        send("-")
        time.sleep(0.5)
        ok &= check(opt("ime_page") == "0", "- returns to first page")
        send("\x1b")
        time.sleep(0.4)

        # Left/Right move a per-character caret through the raw pinyin;
        # typing/backspace edits at the caret; the letter right of the caret
        # gets the inverse highlight (no mark at end).
        send("nihao")
        time.sleep(0.7)
        ok &= check(opt("ime_caret") == "5", "caret at end after typing nihao")
        send("\x1b[D")  # Left -> caret 4, right letter o
        time.sleep(0.5)
        ok &= check(opt("ime_caret") == "4", "Left moves caret one character left")
        ok &= check("#[bg=colour220,fg=colour239,bold]o" in preedit(),
                    "letter right of caret gets inverse highlight")
        send("\x1b[D")  # Left -> caret 3, right letter a
        time.sleep(0.5)
        ok &= check(opt("ime_caret") == "3" and
                    "#[bg=colour220,fg=colour239,bold]a" in preedit(),
                    "second Left highlights right-side a")
        send("x")  # insert at caret 3 -> nihxao
        time.sleep(0.6)
        ok &= check(opt("ime_pinyin") == "nihxao" and opt("ime_caret") == "4",
                    "typing inserts at pinyin caret (got %r caret %s)" %
                    (opt("ime_pinyin"), opt("ime_caret")))
        send("\x7f")  # backspace at caret 4 deletes x -> nihao
        time.sleep(0.5)
        ok &= check(opt("ime_pinyin") == "nihao" and opt("ime_caret") == "3",
                    "backspace deletes before caret in mid-pinyin")
        send("\x1b[C")  # Right -> caret 4
        time.sleep(0.4)
        send("\x1b[C")  # Right -> caret 5 (end, no highlight)
        time.sleep(0.4)
        ok &= check(opt("ime_caret") == "5" and "bg=colour220" not in preedit(),
                    "Right reaches end and clears cursor highlight")
        send("\x1b")
        time.sleep(0.4)

        # Long sentence: sentence candidate first, not last-syllable fallback
        reset_pane()
        send("kanyixiazhegemulu", 0.02)
        time.sleep(0.6)
        ok &= check(opt("ime_pinyin") == "kanyixiazhegemulu", "long pinyin accumulated")
        ok &= check("看一下这个目录" in plain(bar()), "long input gives whole sentence 看一下这个目录")
        ok &= check("论坛" not in plain(bar()) and "1.路" not in plain(bar()),
                    "no last-syllable (lu) candidates for long input")
        send("1")
        time.sleep(0.5)
        ok &= check("看一下这个目录" in pane_text(), "digit 1 commits whole sentence")
        ok &= check(opt("ime_pinyin") == "", "long sentence commit clears pinyin")

        # Prefix candidate: selecting it keeps the remaining pinyin for further input
        reset_pane()
        send("kanyixiazhegemulu", 0.02)
        time.sleep(0.6)
        send("2")  # 看一下
        time.sleep(0.6)
        ok &= check(opt("ime_pinyin") == "zhegemulu", "prefix candidate leaves remaining pinyin")
        ok &= check("1.这个目录" in plain(bar()), "remaining pinyin offers 这个目录")
        send("1")
        time.sleep(0.5)
        ok &= check("看一下这个目录" in pane_text(), "remaining selection commits full sentence")
        ok &= check(opt("ime_pinyin") == "", "prefix flow clears pinyin after full commit")

        # Rime userdb was created for learning
        ok &= check(os.path.isdir(os.path.join(rime_user, "tmux_pinyin.userdb")),
                    "Rime userdb created for user learning")

        # Split panes: input follows the focused pane and switching clears
        # uncommitted pinyin; the bar stays on the global bottom lines.
        left_id = tmux("display-message", "-p", "-t", SESSION + ":0.0", "#{pane_id}")
        right_id = tmux("split-window", "-h", "-P", "-F", "#{pane_id}",
                        "-t", SESSION + ":0.0", "sh")
        time.sleep(0.5)
        tmux("select-pane", "-t", left_id)
        time.sleep(0.5)
        for pid in (left_id, right_id):
            tmux("send-keys", "-t", pid, "-l", "clear")
            tmux("send-keys", "-t", pid, "Enter")
        time.sleep(0.5)
        ok &= check(opt("ime_pane") == left_id, "selecting the left pane retargets IME")
        send("nihao")
        time.sleep(0.7)
        ok &= check(opt("ime_pinyin") == "nihao", "pinyin typed in left pane before split switch")
        os.write(master, "\x02\x1b[C".encode())  # Ctrl+B then Right -> select right pane
        time.sleep(0.7)
        active_right = any(ln.startswith(right_id + ":1")
                           for ln in tmux("list-panes", "-t", SESSION + ":0",
                                          "-F", "#{pane_id}:#{pane_active}").splitlines())
        ok &= check(active_right, "Ctrl+B Right focuses the right pane while in ime key-table")
        ok &= check(opt("ime_pinyin") == "" and plain(bar()).strip() == "",
                    "switching panes clears uncommitted pinyin and candidates")
        left_before = tmux("capture-pane", "-p", "-t", left_id)
        right_before = tmux("capture-pane", "-p", "-t", right_id)
        send("1")
        time.sleep(0.5)
        right_text = tmux("capture-pane", "-p", "-t", right_id)
        left_text = tmux("capture-pane", "-p", "-t", left_id)
        ok &= check("1" in right_text and right_text != right_before and left_text == left_before,
                    "literal 1 after switch lands in the focused (right) pane")
        send("shijie")
        time.sleep(0.7)
        ok &= check("世界" in plain(bar()), "candidates still work in the right pane")
        left_before = left_text
        send(" ")
        time.sleep(0.6)
        right_text = tmux("capture-pane", "-p", "-t", right_id)
        left_text = tmux("capture-pane", "-p", "-t", left_id)
        ok &= check("世界" in right_text and left_text == left_before,
                    "committed 世界 lands in the focused (right) pane")
        left_before = left_text
        send(" ")
        time.sleep(0.3)
        send("7")
        time.sleep(0.5)
        right_text = tmux("capture-pane", "-p", "-t", right_id)
        left_text = tmux("capture-pane", "-p", "-t", left_id)
        ok &= check(re.search(r"世界\s+7", right_text) is not None and left_text == left_before,
                    "empty-buffer Space and digit pass through to the focused pane")
        tmux("select-pane", "-t", left_id)
        time.sleep(0.5)
        ok &= check(opt("ime_pane") == left_id, "select-pane back retargets IME")
        left_before = tmux("capture-pane", "-p", "-t", left_id)
        right_before = tmux("capture-pane", "-p", "-t", right_id)
        send("nihao")
        time.sleep(0.7)
        send("1")
        time.sleep(0.5)
        left_text = tmux("capture-pane", "-p", "-t", left_id)
        right_text = tmux("capture-pane", "-p", "-t", right_id)
        ok &= check("你好" in left_text and left_text != left_before and right_text == right_before,
                    "select-pane back: 你好 lands in the left pane again")

        # Mouse pane switching while in Chinese mode: click the right pane
        # (client is 80x20 with 3 status lines, so row 5 is pane content).
        send("nihao")
        time.sleep(0.7)
        ok &= check(opt("ime_pinyin") == "nihao", "pinyin before mouse pane click")
        os.write(master, b"\x1b[<0;60;5M\x1b[<0;60;5m")
        time.sleep(0.7)
        active_right = any(ln.startswith(right_id + ":1")
                           for ln in tmux("list-panes", "-t", SESSION + ":0",
                                          "-F", "#{pane_id}:#{pane_active}").splitlines())
        ok &= check(active_right, "mouse click focuses the right pane in Chinese mode")
        ok &= check(opt("ime_pane") == right_id and opt("ime_pinyin") == "" and
                    plain(bar()).strip() == "",
                    "mouse pane switch retargets IME and clears uncommitted pinyin")
        left_before = tmux("capture-pane", "-p", "-t", left_id)
        right_before = tmux("capture-pane", "-p", "-t", right_id)
        send("shijie")
        time.sleep(0.7)
        send(" ")
        time.sleep(0.6)
        right_text = tmux("capture-pane", "-p", "-t", right_id)
        left_text = tmux("capture-pane", "-p", "-t", left_id)
        ok &= check("世界" in right_text and right_text != right_before and left_text == left_before,
                    "after mouse switch, 世界 commits to the right pane")
        os.write(master, b"\x1b[<0;10;5M\x1b[<0;10;5m")
        time.sleep(0.7)
        active_left = any(ln.startswith(left_id + ":1")
                          for ln in tmux("list-panes", "-t", SESSION + ":0",
                                         "-F", "#{pane_id}:#{pane_active}").splitlines())
        ok &= check(active_left and opt("ime_pane") == left_id,
                    "mouse click back focuses and retargets the left pane")
        tmux("kill-pane", "-t", right_id)
        time.sleep(0.5)
        send("\x1b")
        time.sleep(0.4)
        reset_pane()

        # Narrow terminal: both input lines converge without broken wide chars
        send("\x1b")
        time.sleep(0.4)
        send("nihao")
        time.sleep(0.7)
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 20, 35, 0, 0))
        os.kill(proc.pid, signal.SIGWINCH)
        tmux("resize-window", "-t", SESSION + ":0", "-x", "35", "-y", "20")
        time.sleep(0.8)
        ok &= check(tmux("display-message", "-p", "#{client_width}") == "35",
                    "client resized to 35 columns")
        for name, getter in (("candidate", bar), ("preedit", preedit)):
            line = getter()
            d = disp_width(plain(line))
            ok &= check(d <= 35, "narrow 35-col %s line fits (got %d)" % (name, d))
        ok &= check("1.你好" in plain(bar()), "at least one candidate still visible on narrow screen")

        # Latency benchmark through the real client path (daemon already warm)
        sock = opt("ime_socket")
        server = opt("ime_server_socket")
        client = os.path.join(ROOT, "bin", "ime_key.sh")
        send("\x1b")
        time.sleep(0.3)

        def timed(*args):
            t0 = time.perf_counter()
            subprocess.run([client, sock, server, *args], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
            return (time.perf_counter() - t0) * 1000.0

        key_times = [timed("key", c) for c in "kanyixiazhegemulu"]
        key_times.sort()
        med = key_times[len(key_times) // 2]
        print("BENCH: key median %.2f ms, max %.2f ms" % (med, key_times[-1]))
        ok &= check(med < 30.0, "key latency median below 30ms (%.2f ms)" % med)
        subprocess.run([client, sock, server, "cancel"], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        pass_times = sorted(timed("commit", "Space") for _ in range(5))
        pmed = pass_times[len(pass_times) // 2]
        print("BENCH: passthrough median %.2f ms, max %.2f ms" % (pmed, pass_times[-1]))
        ok &= check(pmed < 20.0, "passthrough latency median below 20ms (%.2f ms)" % pmed)
    finally:
        tmux("detach-client", "-t", SESSION)
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
        os.close(master)
        subprocess.run(["tmux", "-L", SOCK, "kill-server"], stderr=subprocess.DEVNULL)
        time.sleep(0.5)
        shutil.rmtree(rime_user, ignore_errors=True)
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
