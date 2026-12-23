#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/lib
docker run --rm --pull never --network none --memory 400m --memory-swap 400m --cpus 1 --cpuset-cpus 8 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=16m \
    --mount "type=bind,source=$PWD/filter.cpp,destination=/src.cpp,readonly" \
    --mount "type=bind,source=$PWD/build/lib,destination=/out" \
    --entrypoint /bin/bash -w /out cpnx-rtl-cosim:26.04 -ec '
    g++ -std=c++17 -O3 -mavx2 -Wall -Wextra -Werror -fPIC -shared /src.cpp -o filter.so
    g++ -std=c++17 -O3 -DREFERENCE -Wall -Wextra -Werror -fPIC -shared /src.cpp -o oracle.so'
mv build/lib/filter.so build/lib/oracle.so .
sha256sum filter.cpp filter.so oracle.so | tee filter.sha256
