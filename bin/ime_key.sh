#!/bin/sh
# Wrapper called from tmux key bindings.
# Usage: ime_key.sh SOCKET TMUX_SOCKET command [args...]
# Sends the command to the daemon; starts the daemon and retries if needed.
DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
SOCK=$1
SERVER=$2
shift 2
CLIENT="$DIR/bin/ime_client"

send() {
    if [ -x "$CLIENT" ]; then
        "$CLIENT" "$SOCK" "$@"
    else
        PY=$("$DIR/bin/ime_python.sh")
        "$PY" -S "$DIR/bin/ime_client.py" "$SOCK" "$@"
    fi
}

if send "$@"; then
    exit 0
fi

PY=$("$DIR/bin/ime_python.sh")
if [ -d "$DIR/data/lib" ]; then
    LD_LIBRARY_PATH="$DIR/data/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export LD_LIBRARY_PATH
fi

# Retry in case a stale daemon from a previous tmux server is still exiting
# (it releases the lock/socket within about a second).
for attempt in 1 2 3; do
    "$PY" "$DIR/bin/ime_daemon.py" --socket "$SOCK" --tmux-socket "$SERVER" --daemonize
    i=0
    while [ "$i" -lt 200 ]; do
        [ -S "$SOCK" ] && break
        i=$((i + 1))
        sleep 0.05
    done
    if send "$@"; then
        exit 0
    fi
    sleep 0.3
done
exit 1
