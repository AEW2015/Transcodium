#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d "$PWD/build.XXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
cp ../../again/terra/post.cpp "$tmp"/frozen.hpp
cp adaptive.cpp fast.cpp "$tmp"
(cd "$tmp" && echo 'cb778412134029a7991ce21077335cbe358e65a3bbaea21d4ea61ba6f7428f9b  frozen.hpp' | sha256sum --check)
docker run --rm --pull never --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --user "$(id -u):$(id -g)" \
  --cpuset-cpus 0 --cpus 1 --memory 700m --memory-swap 700m --tmpfs /tmp:rw,nosuid,nodev,size=64m \
  --mount "type=bind,source=$tmp,target=/work" -w /work \
  cpnx-rtl-cosim:26.04 g++ -std=c++17 -O3 -march=native -fPIC -shared -o fast.so fast.cpp
cmp adaptive.cpp "$tmp"/adaptive.cpp
cmp fast.cpp "$tmp"/fast.cpp
cp "$tmp"/fast.so .
sha256sum adaptive.cpp fast.cpp fast.so
