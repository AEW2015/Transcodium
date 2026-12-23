#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
if command -v g++ >/dev/null; then
    g++ -std=c++17 -O3 -msse2 -fPIC -shared search.cpp -o build/search.so
else
    docker run --rm --pull never --network none --memory 512m --memory-swap 512m --cpus 1 \
      --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=96m \
      --mount "type=bind,source=$PWD/search.cpp,destination=/src.cpp,readonly" \
      --mount "type=bind,source=$PWD/build,destination=/out" \
      --entrypoint /usr/bin/g++ cpnx-rtl-cosim:26.04 -std=c++17 -O3 -msse2 -fPIC -shared /src.cpp -o /out/search.so
fi
