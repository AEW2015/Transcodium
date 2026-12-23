#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
docker run --rm --pull never --network none --memory 350m --memory-swap 350m --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD,destination=/code,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /bin/bash -w /code cpnx-rtl-cosim:26.04 -ec '
nice -n 19 g++ -std=c++17 -O3 -march=native -shared -fPIC cost.cpp -o /out/cost.so'
sha256sum cost.cpp build/cost.so >build/sources.sha256
