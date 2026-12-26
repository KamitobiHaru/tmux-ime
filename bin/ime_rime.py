#!/usr/bin/env python3
"""ctypes wrapper around data/librime_shim.so (the librime C API shim)."""
import ctypes
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHIM_PATH = os.environ.get("IME_BAR_SHIM") or os.path.join(ROOT, "data", "librime_shim.so")


def prepare_rime_dirs(shared_dir, user_dir):
    """Make the user data dir and patch the schema's opencc path to an absolute one.

    Rime resolves simplifier/opencc_config relative to its own data path, which
    did not find our vendored opencc/t2s.json in testing; an absolute path in a
    user-dir copy of the schema is reliable and survives plugin relocation.
    """
    os.makedirs(user_dir, exist_ok=True)
    os.makedirs(os.path.join(user_dir, "logs"), exist_ok=True)
    src = os.path.join(shared_dir, "tmux_pinyin.schema.yaml")
    dst = os.path.join(user_dir, "tmux_pinyin.schema.yaml")
    with open(src, encoding="utf-8") as f:
        text = f.read()
    opencc = os.path.join(shared_dir, "opencc", "t2s.json")
    text = text.replace("opencc_config: opencc/t2s.json",
                        "opencc_config: " + opencc)
    old = None
    if os.path.exists(dst):
        with open(dst, encoding="utf-8") as f:
            old = f.read()
    if old != text:
        with open(dst, "w", encoding="utf-8") as f:
            f.write(text)


class RimeError(RuntimeError):
    pass


class RimeEngine:
    def __init__(self, shared_dir, user_dir, log_dir=None, schema="tmux_pinyin"):
        if not os.path.exists(SHIM_PATH):
            raise RimeError("missing %s; run tools/build_native.sh" % SHIM_PATH)
        prepare_rime_dirs(shared_dir, user_dir)
        if log_dir is None:
            log_dir = os.path.join(user_dir, "logs")
        os.makedirs(log_dir, exist_ok=True)

        self.lib = ctypes.CDLL(SHIM_PATH)
        lib = self.lib
        lib.shim_init.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                  ctypes.c_char_p, ctypes.c_char_p,
                                  ctypes.c_char_p, ctypes.c_size_t]
        lib.shim_init.restype = ctypes.c_int
        lib.shim_process_key.argtypes = [ctypes.c_int, ctypes.c_int]
        lib.shim_process_key.restype = ctypes.c_int
        lib.shim_get_input.restype = ctypes.c_char_p
        lib.shim_get_candidates.argtypes = [ctypes.POINTER(ctypes.c_char_p), ctypes.c_int]
        lib.shim_get_candidates.restype = ctypes.c_int
        lib.shim_get_candidates_ex.argtypes = [ctypes.POINTER(ctypes.c_char_p), ctypes.c_int]
        lib.shim_get_candidates_ex.restype = ctypes.c_int
        lib.shim_free_strings.argtypes = [ctypes.POINTER(ctypes.c_char_p), ctypes.c_int]
        lib.shim_get_caret_pos.restype = ctypes.c_int
        lib.shim_set_caret_pos.argtypes = [ctypes.c_int]
        lib.shim_set_caret_pos.restype = None
        lib.shim_select.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t]
        lib.shim_select.restype = ctypes.c_int
        lib.shim_get_commit.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
        lib.shim_get_commit.restype = ctypes.c_int
        lib.shim_commit_composition.restype = ctypes.c_int
        lib.shim_clear.restype = None
        lib.shim_get_context_info.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
        lib.shim_get_context_info.restype = ctypes.c_int
        lib.shim_set_option.argtypes = [ctypes.c_char_p, ctypes.c_int]
        lib.shim_version.restype = ctypes.c_char_p
        lib.shim_destroy.restype = None

        err = ctypes.create_string_buffer(512)
        rc = lib.shim_init(shared_dir.encode(), user_dir.encode(),
                           log_dir.encode(), schema.encode(), err, 512)
        if rc != 0:
            raise RimeError(err.value.decode("utf-8", "replace") or "librime init failed")

    def version(self):
        v = self.lib.shim_version()
        return v.decode("utf-8", "replace") if v else ""

    def process_key(self, keysym, mask=0):
        return self.lib.shim_process_key(int(keysym), int(mask)) == 1

    def input(self):
        s = self.lib.shim_get_input()
        return s.decode("utf-8", "replace") if s else ""

    def context_info(self):
        pre = ctypes.create_string_buffer(1024)
        prev = ctypes.create_string_buffer(1024)
        clen = ctypes.c_int(0)
        cpos = ctypes.c_int(0)
        self.lib.shim_get_context_info(pre, 1024, prev, 1024,
                                       ctypes.byref(clen), ctypes.byref(cpos))
        return (pre.value.decode("utf-8", "replace"),
                prev.value.decode("utf-8", "replace"), clen.value, cpos.value)

    def candidates(self, limit=100):
        arr = (ctypes.c_char_p * limit)()
        n = self.lib.shim_get_candidates(arr, limit)
        out = [arr[i].decode("utf-8", "replace") for i in range(n)]
        self.lib.shim_free_strings(arr, n)
        return out

    def candidates_detailed(self, limit=100):
        """Return [(text, comment), ...] for the current candidate list."""
        arr = (ctypes.c_char_p * limit)()
        n = self.lib.shim_get_candidates_ex(arr, limit)
        out = []
        for i in range(n):
            raw = arr[i].decode("utf-8", "replace")
            text, _, comment = raw.partition("\t")
            out.append((text, comment))
        self.lib.shim_free_strings(arr, n)
        return out

    def get_caret_pos(self):
        return self.lib.shim_get_caret_pos()

    def set_caret_pos(self, pos):
        self.lib.shim_set_caret_pos(int(pos))

    def select(self, index):
        buf = ctypes.create_string_buffer(512)
        rc = self.lib.shim_select(int(index), buf, 512)
        return rc == 0, buf.value.decode("utf-8", "replace")

    def get_commit(self):
        buf = ctypes.create_string_buffer(1024)
        if self.lib.shim_get_commit(buf, 1024) == 1:
            return buf.value.decode("utf-8", "replace")
        return None

    def commit_composition(self):
        return self.lib.shim_commit_composition() == 1

    def clear(self):
        self.lib.shim_clear()

    def set_option(self, name, value):
        self.lib.shim_set_option(name.encode(), 1 if value else 0)

    def close(self):
        try:
            self.lib.shim_destroy()
        except Exception:
            pass
