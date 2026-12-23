#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d "$PWD/tiler.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
cp tiler.c "$tmp"
docker run --rm --pull never --network none --read-only --cap-drop ALL   --security-opt no-new-privileges --user "$(id -u):$(id -g)"   --cpuset-cpus 5 --cpus 1 --memory 384m --memory-swap 384m --tmpfs /tmp:rw,nosuid,nodev,size=80m   --mount "type=bind,source=$tmp,target=/work" -w /work   cpnx-rtl-cosim:26.04 gcc -std=c11 -Wall -Wextra -Werror -fPIC -O3 -shared -o tiler.so tiler.c
cmp tiler.c "$tmp"/tiler.c
cp "$tmp"/tiler.so .
sha256sum tiler.c tiler.so
