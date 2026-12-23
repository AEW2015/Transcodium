#!/bin/bash
# Offline kbuild only, without hardware or module management.
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d "$PWD/driver.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
python3 -B driver.py "$tmp"
version=$(uname -r)
headers="/usr/src/linux-headers-$version"
base="/usr/src/linux-headers-$(echo "$version" | cut -d- -f1,2)"
test -d "$base"
test -d "$headers"
(cd "$tmp"; sha256sum Makefile lpc7.h lpc7.c >source.sha256)
docker run --rm --pull never --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --user "$(id -u):$(id -g)" \
  --cpuset-cpus 5 --cpus 1 --memory 1g --memory-swap 1g --tmpfs /tmp:rw,nosuid,nodev,size=128m \
  --mount "type=bind,source=$headers,target=$headers,readonly" \
  --mount "type=bind,source=$base,target=$base,readonly" \
  --mount "type=bind,source=$tmp,target=/work" -w /work \
  cpnx-rtl-cosim:26.04 make -j1 KDIR="$headers" CC=x86_64-linux-gnu-gcc W=1 all
(cd "$tmp"; sha256sum --check --quiet source.sha256)
test "$(modinfo -F name "$tmp/lpc7.ko")" = lpc7
[[ $(modinfo -F vermagic "$tmp/lpc7.ko") == "$version "* ]]
mkdir -p driver
cp "$tmp"/{lpc7.ko,lpc7.patch,inputs.json} driver/
(cd driver; modinfo ./lpc7.ko >modinfo.txt;sha256sum {inputs.json,lpc7.ko,lpc7.patch,modinfo.txt} >SHA256SUMS;cat modinfo.txt SHA256SUMS)
