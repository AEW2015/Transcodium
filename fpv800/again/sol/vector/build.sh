#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
docker run --rm --pull never --network none --memory 256m --memory-swap 256m --cpus 1 --cpuset-cpus 2 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=16m \
    --mount "type=bind,source=$PWD,destination=/out" \
    --entrypoint /usr/bin/g++ -w /out cpnx-rtl-cosim:26.04 \
    -std=c++17 -O3 -mavx2 -Wall -Wextra -ffile-prefix-map=/out=. -fPIC -shared filter.cpp -o filter-avx2.so
sha256sum filter.cpp filter-avx2.so
