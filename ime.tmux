#!/bin/sh
# Install / reload tmux-pinyin-bar in the current tmux session.
# Put `run-shell "/path/to/tmux-pinyin-bar/ime.tmux"` in ~/.tmux.conf.
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
KEY="$DIR/bin/ime_key.sh"

# Identify the tmux server and a per-server daemon socket.
SERVER=$(tmux display-message -p '#{socket_path}' 2>/dev/null || true)
if [ -z "$SERVER" ]; then
    SERVER=$(printf '%s' "${TMUX:-}" | cut -d, -f1)
fi
SOCK="/tmp/tmux-pinyin-bar-$(id -u)-$(printf '%s' "$SERVER" | cksum | cut -d' ' -f1).sock"

# Build the C shim/client once (needs cc; librime itself is loaded via dlopen).
if [ ! -f "$DIR/data/librime_shim.so" ] || [ ! -x "$DIR/bin/ime_client" ]; then
    "$DIR/tools/build_native.sh" >/dev/null 2>&1 || true
fi

# Remember original status settings once, for clean uninstall.
orig_status=$(tmux show-options -gv status 2>/dev/null || echo on)
orig_sf0=$(tmux show-options -gv 'status-format[0]' 2>/dev/null || true)
orig_sf1=$(tmux show-options -gv 'status-format[1]' 2>/dev/null || true)
if [ -z "$(tmux show-options -gv @ime_saved_status 2>/dev/null)" ]; then
    tmux set-option -g @ime_saved_status "$orig_status"
fi
if [ -z "$(tmux show-options -gv @ime_saved_sf0 2>/dev/null)" ]; then
    tmux set-option -g @ime_saved_sf0 "$orig_sf0"
fi
if [ -z "$(tmux show-options -gv @ime_saved_sf1 2>/dev/null)" ]; then
    tmux set-option -g @ime_saved_sf1 "$orig_sf1"
fi

# Three bottom lines: [0] preedit, [1] candidates, [2] original window tabs.
# The bottom-most window list stays put while the two input lines sit above it.
tmux set-option -g status 3
tmux set-option -g status-position bottom
tmux set-option -g status-interval 0
tmux set-option -g 'status-format[2]' "$(tmux show-options -gv @ime_saved_sf0)"
tmux set-option -g @ime_socket "$SOCK"
tmux set-option -g @ime_server_socket "$SERVER"

# Start (or reuse) the daemon and initialize the idle bar without blocking tmux.
tmux run-shell -b "exec '$KEY' '$SOCK' '$SERVER' init"
tmux set-hook -g client-resized "run-shell \"'$KEY' '$SOCK' '$SERVER' refresh\""

# Ctrl+B then lowercase e toggles Chinese composition mode (no Shift needed;
# default Ctrl+B i display-message is left untouched).
tmux unbind-key -T prefix I 2>/dev/null || true
tmux bind-key -T prefix e "run-shell \"'$KEY' '$SOCK' '$SERVER' toggle #{pane_id}\""

# Focus changes clear any uncommitted composition immediately (the key
# bindings below also carry #{pane_id}, so the next key is always routed
# correctly even if a hook did not fire).  Appending via -a leaves any
# user-defined hooks for the same events intact.
for h in after-select-pane after-select-window after-split-window after-new-window \
         after-kill-pane after-break-pane after-join-pane after-swap-pane \
         after-switch-client; do
    if ! tmux show-hooks -g "$h" 2>/dev/null | grep -F 'focus #{pane_id}' >/dev/null; then
        tmux set-hook -ag "$h" "run-shell -b \"'$KEY' '$SOCK' '$SERVER' focus #{pane_id}\""
    fi
done

for c in a b c d e f g h i j k l m n o p q r s t u v w x y z; do
    tmux bind-key -T ime "$c" "run-shell \"'$KEY' '$SOCK' '$SERVER' key $c #{pane_id}\""
done
for c in A B C D E F G H I J K L M N O P Q R S T U V W X Y Z; do
    tmux bind-key -T ime "$c" "run-shell \"'$KEY' '$SOCK' '$SERVER' key $c #{pane_id}\""
done
for n in 1 2 3 4 5 6 7 8 9; do
    tmux bind-key -T ime "$n" "run-shell \"'$KEY' '$SOCK' '$SERVER' select $n #{pane_id}\""
done
tmux bind-key -T ime "'"     "run-shell \"'$KEY' '$SOCK' '$SERVER' sep #{pane_id}\""
tmux bind-key -T ime Space   "run-shell \"'$KEY' '$SOCK' '$SERVER' commit Space #{pane_id}\""
tmux bind-key -T ime Enter   "run-shell \"'$KEY' '$SOCK' '$SERVER' commit Enter #{pane_id}\""
tmux bind-key -T ime BSpace  "run-shell \"'$KEY' '$SOCK' '$SERVER' backspace #{pane_id}\""
tmux bind-key -T ime Left    "run-shell \"'$KEY' '$SOCK' '$SERVER' caret -1 Left #{pane_id}\""
tmux bind-key -T ime Right   "run-shell \"'$KEY' '$SOCK' '$SERVER' caret 1 Right #{pane_id}\""
tmux bind-key -T ime Up      "run-shell \"'$KEY' '$SOCK' '$SERVER' hl -1 Up #{pane_id}\""
tmux bind-key -T ime Down    "run-shell \"'$KEY' '$SOCK' '$SERVER' hl 1 Down #{pane_id}\""
tmux bind-key -T ime '='     "run-shell \"'$KEY' '$SOCK' '$SERVER' page 1 = #{pane_id}\""
tmux bind-key -T ime '-'     "run-shell \"'$KEY' '$SOCK' '$SERVER' page -1 - #{pane_id}\""
tmux bind-key -T ime Escape  "run-shell \"'$KEY' '$SOCK' '$SERVER' cancel #{pane_id}\""

# Chinese-mode fullwidth punctuation.  The key's code point is passed as a
# number so shell/tmux quoting never has to touch $, ", ; or \.
bind_punct() {
    tmux bind-key -T ime "$1" "run-shell \"'$KEY' '$SOCK' '$SERVER' punct $2 #{pane_id}\""
}
bind_punct '!' 33
bind_punct '$' 36
bind_punct '^' 94
bind_punct '(' 40
bind_punct ')' 41
bind_punct '_' 95
bind_punct '\' 92
bind_punct '[' 91
bind_punct ']' 93
bind_punct '\;' 59
bind_punct ':' 58
bind_punct '"' 34
bind_punct ',' 44
bind_punct '<' 60
bind_punct '.' 46
bind_punct '>' 62
bind_punct '?' 63
