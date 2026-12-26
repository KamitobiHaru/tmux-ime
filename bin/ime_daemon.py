#!/usr/bin/env python3
"""tmux-pinyin-bar daemon: librime-backed pinyin IME for the tmux status bar.

A small Unix-socket client (bin/ime_client) sends one command per key press.
The daemon owns the Rime session and UI state, and updates tmux with a single
batched `tmux set-option` invocation per change.  No Python process is started
per key press.
"""
import argparse
import fcntl
import json
import os
import signal
import select
import socket
import subprocess
import sys
import traceback

BIN_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BIN_DIR)
if BIN_DIR not in sys.path:
    sys.path.insert(0, BIN_DIR)

import ime_ui  # noqa: E402
from ime_rime import RimeEngine, RimeError  # noqa: E402

MAX_POOL = 100
MAX_RAW = 64
TMUX_BIN = os.environ.get("IME_BAR_TMUX", "tmux")
KEY_BACKSPACE = 0xFF08
KEY_SPACE = 0x20
KEY_ESCAPE = 0xFF1B

# Chinese-mode fullwidth punctuation.  '-'/'=' stay paging keys and '~ @ # % & *
# + { } | /' remain ASCII passthrough; quotes alternate in quote_pairs.
PUNCT_MAP = {
    "!": "！",
    "$": "￥",
    "^": "……",
    "(": "（",
    ")": "）",
    "_": "——",
    "\\": "、",
    "[": "【",
    "]": "】",
    ";": "；",
    ":": "：",
    ",": "，",
    "<": "《",
    ".": "。",
    ">": "》",
    "?": "？",
}
QUOTE_PAIRS = {'"': ("“", "”"), "'": ("‘", "’")}


class Daemon:
    def __init__(self, socket_path, tmux_socket, rime_shared, rime_user, log_path):
        self.socket_path = socket_path
        self.root_bindings_path = socket_path + ".rootbindings"
        self.tmux_socket = tmux_socket
        self.rime_shared = rime_shared
        self.rime_user = rime_user
        self.log_path = log_path
        self.log_fh = None

        self.active = False
        self.pane = ""
        self.raw = ""
        self.display = ""
        self.candidates = []
        self.cand_comments = []
        self.hl = 0
        self.page = 0
        self.caret = 0
        self.quote_open = {ch: True for ch in QUOTE_PAIRS}
        self.width = 80
        self.rime = None
        self.sock = None
        self.lock_fh = None
        self.tmux_sock_id = None
        self.last_rc = 0

    # ---------- logging / lifecycle ----------
    def log(self, msg):
        try:
            if self.log_fh is None:
                self.log_fh = open(self.log_path, "a", encoding="utf-8")
            self.log_fh.write(msg + "\n")
            self.log_fh.flush()
        except Exception:
            pass

    def tmux(self, *args, check=False):
        try:
            p = subprocess.run([TMUX_BIN, "-S", self.tmux_socket, *args],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.last_rc = p.returncode
            if p.returncode != 0:
                self.log("tmux %r failed rc=%d err=%r" %
                         (args, p.returncode, p.stderr.strip()[:300]))
            return p.stdout.strip()
        except Exception as e:
            self.last_rc = 1
            self.log("tmux %r exception %r" % (args, e))
            return ""

    def tmux_batch(self, options):
        """Run several set-option commands in one tmux process."""
        args = []
        for i, (name, value) in enumerate(options):
            if i:
                args.append(";")
            args += ["set-option", "-g", name, value]
        self.tmux(*args, check=True)

    def query_width(self):
        try:
            w = int(self.tmux("display-message", "-p", "#{client_width}") or 80)
            return max(20, w)
        except ValueError:
            return 80

    def bind(self):
        parent = os.path.dirname(self.socket_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        lock_path = self.socket_path + ".lock"
        self.lock_fh = open(lock_path, "a+")
        try:
            fcntl.flock(self.lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.log("another daemon is starting/running")
            sys.exit(0)
        try:
            os.unlink(self.socket_path)
        except FileNotFoundError:
            pass
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.socket_path)
        os.chmod(self.socket_path, 0o600)
        self.sock.listen(64)
        with open(self.socket_path + ".pid", "w") as f:
            f.write(str(os.getpid()))

    def init_rime(self):
        libdir = os.path.join(ROOT, "data", "lib")
        if os.path.isdir(libdir) and not os.environ.get("IME_BAR_LIB_DIR"):
            os.environ["IME_BAR_LIB_DIR"] = libdir
        self.rime = RimeEngine(self.rime_shared, self.rime_user,
                               os.path.join(self.rime_user, "logs"))
        self.rime.set_option("ascii_mode", False)
        self.log("librime %s ready (shared=%s user=%s)" %
                 (self.rime.version(), self.rime_shared, self.rime_user))

    def cleanup(self):
        try:
            if os.path.exists(self.root_bindings_path):
                self.restore_keys()
        except Exception:
            pass
        try:
            if self.rime:
                self.rime.close()
        except Exception:
            pass
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass
        for p in (self.socket_path, self.socket_path + ".pid"):
            try:
                os.unlink(p)
            except OSError:
                pass

    # ---------- root key-table capture ----------
    def _binding_lines(self, table):
        out = self.tmux("list-keys", "-T", table)
        return [ln for ln in out.splitlines() if ln.startswith("bind-key ")]

    @staticmethod
    def _binding_keys(lines):
        keys = []
        for ln in lines:
            parts = ln.split(None, 4)
            if len(parts) >= 4 and parts[0] == "bind-key":
                keys.append(parts[3])
        return keys

    @staticmethod
    def _binding_key(line):
        parts = line.split(None, 4)
        return parts[3] if len(parts) >= 4 and parts[0] == "bind-key" else None

    def _source_lines(self, lines):
        if not lines:
            return
        tmp = self.socket_path + ".src"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            self.tmux("source-file", tmp)
        except OSError as e:
            self.log("cannot write %s: %r" % (tmp, e))
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def activate_keys(self):
        """Temporarily bind the ime key list in the root table.

        The ime table is the single interception list; root keeps all mouse
        and custom bindings untouched except the overlapping keys, which are
        saved so restore_keys() can put them back.
        """
        if os.path.exists(self.root_bindings_path):
            self.restore_keys()
        ime_lines = self._binding_lines("ime")
        if not ime_lines:
            self.log("activate_keys: no ime-table bindings found")
            return False
        keys = self._binding_keys(ime_lines)
        root_lines = self._binding_lines("root")
        root_by_key = {}
        for ln in root_lines:
            key = self._binding_key(ln)
            if key:
                root_by_key.setdefault(key, []).append(ln)
        saved = []
        for key in keys:
            saved.extend(root_by_key.get(key, []))
        try:
            with open(self.root_bindings_path, "w", encoding="utf-8") as f:
                json.dump({"keys": keys, "saved": saved}, f)
        except OSError as e:
            self.log("activate_keys: cannot write %s: %r" %
                     (self.root_bindings_path, e))
            return False
        overrides = [ln.replace(" -T ime ", " -T root ", 1) for ln in ime_lines]
        self._source_lines(overrides)
        self.tmux("set-option", "key-table", "root")
        return True

    def restore_keys(self):
        """Undo activate_keys(): unbind our keys and restore saved root ones."""
        try:
            with open(self.root_bindings_path, encoding="utf-8") as f:
                state = json.load(f)
        except FileNotFoundError:
            return False
        except Exception as e:
            self.log("restore_keys: cannot read %s: %r" %
                     (self.root_bindings_path, e))
            return False
        keys = state.get("keys", [])
        saved = state.get("saved", [])
        lines = ["unbind-key -T root %s" % key for key in keys]
        lines.extend(saved)
        self._source_lines(lines)
        try:
            os.unlink(self.root_bindings_path)
        except OSError:
            pass
        self.tmux("set-option", "key-table", "root")
        return True

    # ---------- Rime state ----------
    def _has_ascii(self, s):
        return any(c.isascii() and (c.isalpha() or c == "'") for c in s)

    def _raw_offset(self):
        """Length of the already-selected prefix inside Rime's raw input."""
        if not self.rime:
            return 0
        return max(0, len(self.rime.input()) - len(self.raw))

    def _sync_caret_from_rime(self):
        if not self.rime:
            self.caret = 0
            return
        pos = self.rime.get_caret_pos()
        if pos < 0:
            return
        self.caret = max(0, min(len(self.raw), pos - self._raw_offset()))

    def reset_quotes(self):
        self.quote_open = {ch: True for ch in QUOTE_PAIRS}

    def refresh_from_rime(self):
        preedit, _preview, _clen, _cpos = self.rime.context_info()
        clean = preedit.replace(" ", "")
        idx = 0
        while idx < len(clean) and not (clean[idx].isascii() and
                                       (clean[idx].isalpha() or clean[idx] == "'")):
            idx += 1
        self.display = clean
        self.raw = clean[idx:]
        if clean:
            details = self.rime.candidates_detailed(MAX_POOL)
            self.candidates = [(w, 0, False) for w, _c in details]
            self.cand_comments = [c for _w, c in details]
        else:
            self.candidates = []
            self.cand_comments = []
        if not self.candidates:
            self.hl = 0
            self.page = 0
        self._sync_caret_from_rime()

    def clear_composition(self):
        if self.rime:
            self.rime.clear()
        self.raw = ""
        self.display = ""
        self.candidates = []
        self.cand_comments = []
        self.hl = 0
        self.page = 0
        self.caret = 0

    def sync_focus(self, *args):
        """Retarget to the focused pane passed by the key binding (a %N arg).

        Returns (pane_changed, composition_cleared).  Leaving the pane that
        held an uncommitted composition clears it, so half-typed pinyin can
        never be committed into the newly focused pane.
        """
        cand = ""
        for arg in reversed(args):
            if arg.startswith("%"):
                cand = arg
                break
        if not cand or cand == self.pane:
            return False, False
        had_comp = bool(self.raw or self.display or self.candidates)
        if self.active:
            self.clear_composition()
        self.pane = cand
        self.reset_quotes()
        return True, had_comp

    def pane_gone(self):
        if not self.active:
            return
        self.active = False
        self.clear_composition()
        self.tmux("set-option", "key-table", "root")
        self.render()

    def send_word(self, word):
        if not word or not self.pane:
            return
        self.tmux("send-keys", "-t", self.pane, "-l", "--", word)
        if self.last_rc != 0:
            self.pane_gone()

    def passthrough(self, key, literal=False):
        if not self.pane:
            return
        if literal:
            self.tmux("send-keys", "-t", self.pane, "-l", "--", key)
        else:
            self.tmux("send-keys", "-t", self.pane, key)
        if self.last_rc != 0:
            self.pane_gone()

    def maybe_commit(self):
        """Consume commit text if Rime produced any; return True if committed."""
        text = self.rime.get_commit()
        if text:
            self.send_word(text)
            self.clear_composition()
            return True
        return False

    def after_key(self):
        if self.maybe_commit():
            return
        self.refresh_from_rime()
        self.hl = 0
        self.page = 0

    def after_select(self):
        if self.maybe_commit():
            return
        preedit, _preview, _clen, _cpos = self.rime.context_info()
        clean = preedit.replace(" ", "")
        if clean and not self._has_ascii(clean):
            # Whole composition was selected (sentence candidate): commit it.
            self.rime.commit_composition()
            if not self.maybe_commit():
                self.clear_composition()
            return
        self.refresh_from_rime()
        self.hl = 0
        self.page = 0

    # ---------- rendering ----------
    def render(self):
        comment = ""
        if (self.active and self.display and self.cand_comments and
                0 <= self.hl < len(self.cand_comments)):
            comment = self.cand_comments[self.hl]
        shown = ime_ui.segment_pinyin(self.raw, comment) if self.active else ""
        hl_pos = ime_ui.cursor_highlight_pos(self.raw, shown, self.caret) \
            if self.active and shown else -1
        preedit = ime_ui.render_preedit(self.active, shown, hl_pos, self.width)
        cands, self.page = ime_ui.render_candidates(
            self.active, self.display, self.candidates, self.hl, self.page, self.width)
        self.tmux_batch([
            ("@ime_active", "on" if self.active else "off"),
            ("@ime_pinyin", self.raw),
            ("@ime_hl", str(self.hl)),
            ("@ime_page", str(self.page)),
            ("@ime_caret", str(self.caret)),
            ("@ime_pane", self.pane),
            ("status-format[0]", preedit),
            ("status-format[1]", cands),
        ])

    # ---------- commands ----------
    def cmd_init(self):
        if os.path.exists(self.root_bindings_path):
            self.restore_keys()
        self.tmux("set-option", "key-table", "root")
        self.active = False
        self.pane = ""
        self.reset_quotes()
        self.clear_composition()
        self.tmux_batch([
            ("status", "3"),
            ("status-position", "bottom"),
            ("status-interval", "0"),
        ])
        self.width = self.query_width()
        self.render()

    def cmd_toggle(self, args):
        if self.active:
            self.restore_keys()
            self.tmux("set-option", "key-table", "root")
            self.active = False
            self.reset_quotes()
            self.clear_composition()
            self.render()
        else:
            self.pane = (args[0] if args else "") or self.pane or os.environ.get("TMUX_PANE", "")
            self.active = True
            self.reset_quotes()
            self.clear_composition()
            if not self.activate_keys():
                self.active = False
                self.render()
                return
            self.width = self.query_width()
            self.render()

    def cmd_refresh(self):
        self.width = self.query_width()
        self.render()

    def cmd_focus(self, args):
        if not self.active:
            return
        pane = args[0] if args else ""
        if not pane.startswith("%"):
            pane = self.tmux("display-message", "-p", "#{pane_id}")
        changed, _cleared = self.sync_focus(pane)
        if changed:
            self.render()

    def cmd_key(self, args):
        if not self.active or not args:
            return
        c = args[0]
        if not (c.isalpha() and len(c) == 1):
            return
        self.sync_focus(*args[1:])
        if len(self.raw) >= MAX_RAW:
            return
        self.rime.process_key(ord(c.lower()), 0)
        self.after_key()
        self.render()

    def cmd_sep(self, args):
        if not self.active:
            return
        self.sync_focus(*args)
        if self.display or self.rime.input():
            prev_sep = (self.caret > 0 and self.caret <= len(self.raw) and
                        self.raw[self.caret - 1] == "'")
            if len(self.raw) < MAX_RAW and not prev_sep:
                self.rime.process_key(ord("'"), 0)
                self.after_key()
                self.render()
        else:
            self.punct_output("'")

    def cmd_punct(self, args):
        if not self.active or not args:
            return
        self.sync_focus(*args[1:])
        try:
            ch = chr(int(args[0]))
        except (ValueError, OverflowError):
            return
        if ch not in PUNCT_MAP and ch not in QUOTE_PAIRS:
            return
        was_composing = bool(self.display or self.rime.input() or self.candidates)
        if was_composing:
            self.commit_for_punct()
        self.punct_output(ch)
        if was_composing:
            self.render()

    def punct_output(self, ch):
        """Send the fullwidth punctuation for ch to the focused pane."""
        if ch in QUOTE_PAIRS:
            pair = QUOTE_PAIRS[ch]
            opening = self.quote_open.get(ch, True)
            self.quote_open[ch] = not opening
            out = pair[0] if opening else pair[1]
        else:
            out = PUNCT_MAP.get(ch, ch)
        self.send_word(out)

    def commit_for_punct(self):
        """Commit the highlighted candidate (and any remaining composition)."""
        if self.candidates:
            idx = max(0, min(len(self.candidates) - 1, self.hl))
            ok, _ = self.rime.select(idx)
            if ok and self.maybe_commit():
                return
        if self.display or self.rime.input():
            self.rime.commit_composition()
            if self.maybe_commit():
                return
            raw = self.raw
            self.clear_composition()
            if raw:
                self.send_word(raw.replace("'", ""))
        else:
            self.clear_composition()

    def cmd_caret(self, args):
        if not self.active:
            return
        self.sync_focus(*args)
        if self.display or self.rime.input():
            try:
                delta = int(args[0])
            except (ValueError, IndexError):
                return
            new_pos = max(0, min(len(self.raw), self.caret + delta))
            if new_pos != self.caret:
                self.rime.set_caret_pos(self._raw_offset() + new_pos)
                self.caret = new_pos
            self.refresh_from_rime()
            self.caret = max(0, min(len(self.raw), new_pos))
            self.hl = 0
            self.page = 0
            self.render()
        elif len(args) > 1:
            self.passthrough(args[1])

    def cmd_backspace(self, args):
        if not self.active:
            return
        self.sync_focus(*args)
        if self.display or self.rime.input():
            self.rime.process_key(KEY_BACKSPACE, 0)
            self.after_key()
            self.render()
        else:
            self.passthrough("BSpace")

    def cmd_select(self, args):
        if not self.active or not args:
            return
        self.sync_focus(*args)
        if not self.display:
            self.passthrough(args[0], literal=True)
            return
        try:
            n = int(args[0])
        except ValueError:
            return
        idx = self.page + n - 1
        if 1 <= n <= 9 and 0 <= idx < len(self.candidates):
            ok, _ = self.rime.select(idx)
            if ok:
                self.after_select()
            self.render()

    def cmd_commit(self, args):
        if not self.active:
            return
        arg = args[0] if args else ""
        self.sync_focus(*args[1:])
        if self.display or self.rime.input():
            if arg == "Enter":
                if any(not c.isascii() for c in self.display):
                    # A prefix candidate is selected inside the composition.
                    self.rime.commit_composition()
                    if not self.maybe_commit():
                        self.clear_composition()
                else:
                    raw = self.rime.input() or self.raw
                    self.passthrough(raw.replace("'", ""), literal=True)
                    self.clear_composition()
            else:
                # Space commits the highlighted candidate (not necessarily the
                # first one), through the same path as a digit selection.
                if 0 <= self.hl < len(self.candidates):
                    ok, _ = self.rime.select(self.hl)
                    if ok:
                        self.after_select()
            self.render()
        else:
            if arg == "Space":
                self.passthrough(" ", literal=True)
            else:
                self.passthrough("Enter")

    def cmd_hl(self, args):
        if not self.active:
            return
        self.sync_focus(*args)
        if self.display and self.candidates:
            try:
                delta = int(args[0])
            except (ValueError, IndexError):
                return
            self.hl = max(0, min(len(self.candidates) - 1, self.hl + delta))
            self.render()
        elif len(args) > 1:
            self.passthrough(args[1])

    def cmd_page(self, args):
        if not self.active:
            return
        self.sync_focus(*args)
        if self.display and self.candidates:
            try:
                delta = int(args[0])
            except (ValueError, IndexError):
                return
            step = max(1, (self.width - 2) // 4)
            self.page = max(0, min(len(self.candidates) - 1, self.page + delta * step))
            self.hl = self.page
            self.render()
        elif len(args) > 1:
            self.passthrough(args[1], literal=True)

    def cmd_cancel(self, args=None):
        if not self.active:
            return
        self.sync_focus(*(args or []))
        if self.display or self.rime.input() or self.candidates:
            self.clear_composition()
            self.render()
        else:
            self.passthrough("Escape")

    def handle(self, line):
        parts = line.strip().split()
        if not parts:
            return
        cmd, args = parts[0], parts[1:]
        if cmd == "init":
            self.cmd_init()
        elif cmd == "toggle":
            self.cmd_toggle(args)
        elif cmd == "refresh":
            self.cmd_refresh()
        elif cmd == "focus":
            self.cmd_focus(args)
        elif cmd == "key":
            self.cmd_key(args)
        elif cmd == "sep":
            self.cmd_sep(args)
        elif cmd == "punct":
            self.cmd_punct(args)
        elif cmd == "caret":
            self.cmd_caret(args)
        elif cmd == "backspace":
            self.cmd_backspace(args)
        elif cmd == "select":
            self.cmd_select(args)
        elif cmd == "commit":
            self.cmd_commit(args)
        elif cmd == "hl":
            self.cmd_hl(args)
        elif cmd == "page":
            self.cmd_page(args)
        elif cmd == "cancel":
            self.cmd_cancel(args)
        elif cmd == "ping":
            pass
        elif cmd == "shutdown":
            self.cleanup()
            os._exit(0)
        else:
            self.log("unknown command %r" % line)

    # ---------- main loop ----------
    def server_alive(self):
        if not self.tmux_socket or self.tmux_sock_id is None:
            return True
        try:
            if os.stat(self.tmux_socket).st_ino != self.tmux_sock_id:
                return False
        except OSError:
            return False
        # tmux can leave its socket file behind after kill-server; a refused
        # connect is the reliable signal that the server is gone.
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(0.2)
            s.connect(self.tmux_socket)
            s.close()
            return True
        except OSError:
            return False

    def serve(self):
        self.bind()
        if self.tmux_socket:
            try:
                self.tmux_sock_id = os.stat(self.tmux_socket).st_ino
            except OSError:
                self.tmux_sock_id = None
        self.last_rc = 0
        if os.path.exists(self.root_bindings_path):
            self.log("stale root key overrides found; restoring")
            self.restore_keys()
        self.tmux("set-option", "key-table", "root")
        self.init_rime()
        self.width = self.query_width()
        self.render()

        def _on_signal(signum, frame):
            self.cleanup()
            os._exit(0)

        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, _on_signal)
            except Exception:
                pass
        while True:
            try:
                r, _, _ = select.select([self.sock], [], [], 1.0)
            except InterruptedError:
                continue
            if not self.server_alive():
                self.log("tmux server socket vanished/replaced; exiting")
                break
            if not r:
                continue
            conn, _ = self.sock.accept()
            if not self.server_alive():
                conn.close()
                self.log("tmux server socket vanished/replaced; exiting")
                break
            try:
                conn.settimeout(5.0)
                data = b""
                while b"\n" not in data and len(data) < 4096:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                line = data.split(b"\n", 1)[0].decode("utf-8", "replace")
                try:
                    self.handle(line)
                    reply = b"OK\n"
                except Exception:
                    self.log("error handling %r:\n%s" % (line, traceback.format_exc()))
                    reply = b"ERR\n"
                conn.sendall(reply)
            except Exception:
                self.log("connection error:\n" + traceback.format_exc())
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
        self.cleanup()


def parse_tmux_socket(value):
    if value:
        return value
    env = os.environ.get("TMUX", "")
    return env.split(",", 1)[0] if env else ""


def daemonize(log_path):
    if os.fork() > 0:
        os._exit(0)
    os.setsid()
    if os.fork() > 0:
        os._exit(0)
    os.chdir("/")
    devnull = os.open(os.devnull, os.O_RDWR)
    os.dup2(devnull, 0)
    logfd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    os.dup2(logfd, 1)
    os.dup2(logfd, 2)
    if devnull > 2:
        os.close(devnull)
    if logfd > 2:
        os.close(logfd)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--socket", required=True)
    ap.add_argument("--tmux-socket", default="")
    ap.add_argument("--rime-shared", default=os.path.join(ROOT, "assets", "rime"))
    ap.add_argument("--rime-user", default="")
    ap.add_argument("--log", default="")
    ap.add_argument("--daemonize", action="store_true")
    args = ap.parse_args()

    tmux_socket = parse_tmux_socket(args.tmux_socket)
    rime_user = args.rime_user or os.environ.get("IME_BAR_RIME_USER")
    if not rime_user:
        xdg = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
        rime_user = os.path.join(xdg, "tmux-pinyin-bar", "rime")
    log_path = args.log or os.environ.get("IME_BAR_LOG") or (args.socket + ".log")

    if args.daemonize:
        daemonize(log_path)

    d = Daemon(args.socket, tmux_socket, args.rime_shared, rime_user, log_path)
    try:
        d.serve()
    except Exception:
        d.log("fatal:\n" + traceback.format_exc())
        d.cleanup()
        raise


if __name__ == "__main__":
    main()
