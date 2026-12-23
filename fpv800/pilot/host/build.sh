#!/usr/bin/env bash
# Isolated build and userspace tests only. No device access or module installation.
set -euo pipefail
if (( $# != 1 )) || [[ $1 != /* ]]; then
    echo "usage: $0 /absolute/new-output-directory" >&2
    exit 2
fi
out=$1
here=$(cd "$(dirname "$0")" && pwd -P)
if [[ -e "$out" || -L "$out" || "$out" == *,* || "$out" == *$'\n'* || "$out" == *'"'* ]]; then
    echo "Expected a fresh Docker bind-mount path" >&2
    exit 2
fi
release=7.0.0-48-generic
base=/usr/src/linux-headers-7.0.0-48
headers=/usr/src/linux-headers-$release
for directory in "$base" "$headers"; do
    [[ -d "$directory" ]] || { echo "Missing $directory" >&2; exit 1; }
done
grep -qw avx2 /proc/cpuinfo || { echo "An AVX2 CPU is required for the encoder host tests" >&2; exit 1; }
image=cpnx-rtl-cosim:26.04
id=$(docker image inspect --format '{{.Id}}' "$image")
umask 022
mkdir -m 700 -- "$out"
out=$(cd "$out" && pwd -P)
python3 -IB "$here/stage.py" "$out" "$id"
docker run --rm --pull never --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges --user "$(id -u):$(id -g)" \
    --cpus 1 --memory 1g --memory-swap 1g --tmpfs /tmp:rw,nosuid,nodev,size=128m \
    --mount "type=bind,source=$headers,target=$headers,readonly" \
    --mount "type=bind,source=$base,target=$base,readonly" \
    --mount "type=bind,source=$out,destination=/out" \
    --mount "type=bind,source=$out/driver,destination=/work" \
    --entrypoint /bin/bash -w /work "$id" /out/compile.sh
(cd "$out" && sha256sum --check --quiet SHA256SUMS)
printf '%s\n' "Verified offline host and driver build in $out"
