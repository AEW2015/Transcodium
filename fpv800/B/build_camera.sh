#!/bin/bash
# Host-only video preparation. Requires x86-64 AVX2.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
docker run --rm --pull never --network none --memory 1g --memory-swap 1g --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=128m \
    --mount "type=bind,source=$PWD/camera_area.cpp,destination=/src.cpp,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /usr/bin/g++ cpnx-rtl-cosim:26.04 -O3 -mavx2 -ffp-contract=off \
    -fno-math-errno -fPIC -shared /src.cpp -o /out/camera_area.so
