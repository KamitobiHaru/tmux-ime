#!/bin/sh
# Pick a Python interpreter that can load the system/local librime.
# A conda Python may carry an older libstdc++ than librime needs; /usr/bin/python3
# is tried first for that reason.
DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ -d "$DIR/data/lib" ]; then
    LD_LIBRARY_PATH="$DIR/data/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export LD_LIBRARY_PATH
fi

probe() {
    "$1" -c 'import ctypes,sys
for n in ("librime.so.1","librime.so","librime.dylib"):
    try:
        ctypes.CDLL(n); sys.exit(0)
    except OSError:
        pass
sys.exit(1)' >/dev/null 2>&1
}

for py in "$IME_BAR_PYTHON" /usr/bin/python3 python3 python3.14 python3.13 python3.12 python3.11; do
    [ -n "$py" ] || continue
    command -v "$py" >/dev/null 2>&1 || continue
    if probe "$py"; then
        echo "$py"
        exit 0
    fi
done
if [ -x /usr/bin/python3 ]; then
    echo /usr/bin/python3
else
    echo python3
fi
