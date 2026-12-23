#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
docker run --rm --pull never --network none --memory 512m --memory-swap 512m --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD,destination=/code,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /bin/bash -w /code cpnx-rtl-cosim:26.04 -ec '
g++ -std=c++17 -O2 -Wall -Werror replay.cpp -o /out/replay && /out/replay'
