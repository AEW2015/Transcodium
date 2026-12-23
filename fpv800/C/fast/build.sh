#!/bin/bash
# Compiler only. The offline image is a fallback for hosts without g++.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
case "${1:-C}" in
    C) src=tiler.cpp; out=tiler.so ;;
    D)
        src=build/tiler640.cpp
        out=tiler640.so
        grep -Fq 'dest+=384' tiler.cpp
        sed 's/dest+=384/dest+=640/' tiler.cpp >"$src"
        ;;
    *) echo "Usage: $0 [C|D]" >&2; exit 2 ;;
esac
flags=(-std=c++17 -O3 -msse2 -fPIC -Wall -Wextra -Werror -shared)
if command -v g++ >/dev/null; then
    g++ "${flags[@]}" "$src" -o "build/$out"
else
    docker run --rm --pull never --network none --cpus 1 --memory 384m --memory-swap 384m \
      --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
      --mount "type=bind,source=$PWD/$src,destination=/src.cpp,readonly" \
      --mount "type=bind,source=$PWD/build,destination=/out" \
      --entrypoint /usr/bin/g++ cpnx-rtl-cosim:26.04 "${flags[@]}" /src.cpp -o "/out/$out"
fi
sha256sum "$src" "build/$out"
