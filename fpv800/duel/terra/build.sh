#!/bin/bash
# Compile the fixed-size native input adapter only.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p binaries
flags=(-std=c++17 -O3 -mavx2 -fPIC -Wall -Wextra -Werror -shared)
if command -v g++ >/dev/null; then
    g++ "${flags[@]}" condition.cpp -o binaries/condition.so
else
    docker run --rm --pull never --network none --cpus 1 --memory 384m --memory-swap 384m \
      --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
      --mount "type=bind,source=$PWD/condition.cpp,destination=/src.cpp,readonly" \
      --mount "type=bind,source=$PWD/binaries,destination=/out" \
      --entrypoint /usr/bin/g++ cpnx-rtl-cosim:26.04 "${flags[@]}" /src.cpp -o "/out/condition.so"
fi
cp binaries/condition.so condition.tmp
mv condition.tmp condition.so
sha256sum condition.cpp condition.so
