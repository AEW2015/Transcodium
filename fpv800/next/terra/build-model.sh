#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
docker run --rm --pull never --network none --cpus 1 --memory 512m --memory-swap 512m \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=128m \
    --mount "type=bind,source=$PWD/probe.cpp,destination=/src.cpp,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /usr/bin/g++ cpnx-rtl-cosim:26.04 -std=c++17 -O3 -msse2 -fPIC -Wall -Wextra -Werror -shared /src.cpp -o /out/probe.so
sha256sum probe.cpp build/probe.so
