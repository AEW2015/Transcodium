#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/filter
docker run --rm --pull never --network none --cpus 1 --cpuset-cpus 14 --memory 512m --memory-swap 512m \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=128m \
    --mount "type=bind,source=$PWD/post.cpp,destination=/src.cpp,readonly" \
    --mount "type=bind,source=$PWD/build/filter,destination=/out" \
    --entrypoint /usr/bin/g++ cpnx-rtl-cosim:26.04 -std=c++17 -O3 -march=native -fPIC -Wall -Wextra -Werror -Wno-maybe-uninitialized -Wno-uninitialized -shared /src.cpp -o /out/post.so
mv build/filter/post.so post.so
sha256sum post.cpp post.so
