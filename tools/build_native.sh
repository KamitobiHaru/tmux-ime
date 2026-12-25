#!/bin/sh
# Build the librime shim and the tiny Unix-socket client.
set -e
DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
CC=${CC:-cc}
DL=-ldl
[ "$(uname -s)" = "Darwin" ] && DL=""
mkdir -p "$DIR/data"

"$CC" -O2 -shared -fPIC -I "$DIR/native" "$DIR/native/rime_shim.c" \
    -o "$DIR/data/librime_shim.so" $DL
"$CC" -O2 "$DIR/bin/ime_client.c" -o "$DIR/bin/ime_client"
echo "built $DIR/data/librime_shim.so and $DIR/bin/ime_client"
