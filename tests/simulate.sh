#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
output="$root/build/sim"
mode=auto
if [[ $# -gt 1 ]]; then
    printf 'Usage: %s [--host|--docker]\n' "$0" >&2
    exit 2
fi
case "${1:-}" in
    "") ;;
    --host) mode=host ;;
    --docker) mode=docker ;;
    *) printf 'Usage: %s [--host|--docker]\n' "$0" >&2; exit 2 ;;
esac

if [[ "$mode" == auto ]]; then
    if command -v verilator >/dev/null; then mode=host; else mode=docker; fi
fi

if [[ "$mode" == docker ]]; then
    image=cpnx-rtl-cosim:26.04
    if ! command -v docker >/dev/null || ! docker image inspect "$image" >/dev/null 2>&1; then
        printf 'Install Verilator, make and a C++ compiler, or make the local Docker image %s available.\n' "$image" >&2
        exit 1
    fi
    mkdir -p "$output"
    exec docker run --rm --pull never --network none --cpus 2 --memory 4g --memory-swap 4g \
        --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
        --mount "type=bind,source=$root,destination=/source,readonly" \
        --mount "type=bind,source=$output,destination=/source/build/sim" \
        --entrypoint /bin/bash "$image" /source/tests/simulate.sh --host
fi

for tool in verilator make python3; do
    if ! command -v "$tool" >/dev/null; then
        printf 'Missing required tool: %s\n' "$tool" >&2
        exit 1
    fi
done

mkdir -p "$output"
cd -- "$root"
rtl=()
while IFS= read -r file || [[ -n "$file" ]]; do
    [[ -z "$file" ]] || rtl+=("rtl/$file")
done < rtl/rtl.f

if ! verilator --cc --exe --build -j 2 -Wno-fatal \
    --top-module dma_bench_wide --Mdir "$output/obj_dir" \
    rtl/dma_bench_wide.sv rtl/dma_bench.sv "${rtl[@]}" "$root/tests/quad_sim.cpp" \
    >"$output/build.log" 2>&1; then
    tail -n 60 "$output/build.log" >&2
    exit 1
fi

input="$output/input.tiled"
python3 -B tests/generate_input.py "$input"
temporary="$output/result.envelopes.tmp"
trap 'rm -f -- "$temporary"' EXIT
"$output/obj_dir/Vdma_bench_wide" "$input" "$temporary" 2>&1 | tee "$output/sim.log"
mv -f -- "$temporary" "$output/result.envelopes"
printf 'Envelope: %s\n' "$output/result.envelopes"
