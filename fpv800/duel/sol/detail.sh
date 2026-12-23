#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
docker run --rm --pull never --network none --memory 256m --memory-swap 256m --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=24m \
    --mount "type=bind,source=$PWD,destination=/out" \
    --entrypoint /usr/bin/g++ -w /out cpnx-rtl-cosim:26.04 \
    -std=c++17 -O3 -mavx2 -ffile-prefix-map=/out=. -fPIC -shared detail.cpp -o build/detail-new.so
mv build/detail-new.so detail.so
sha256sum detail.cpp detail.so
