#!/usr/bin/env bash
# Build-only. Neither target loads a module or opens the board.
set -euo pipefail
cd "$(dirname "$0")"
mode=${1:-test}
target=../build/linux
mkdir -p "$target"
case "$mode" in
    test)
        sed -n '/^struct pilot_cache {/,/^};/p' lpc7.c >"$target/pilot_cache.h"
        "${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -I"$target" \
            test_split.c -o "$target/test_split"
        "$target/test_split"
        ;;
    module)
        cp lpc7.c lpc7.h pilot.inc split.inc split_format.h Makefile "$target/"
        make -C "$target" -j"${JOBS:-2}" W=1 all
        ;;
    *) echo "Usage: $0 [test|module]" >&2; exit 2;;
esac
