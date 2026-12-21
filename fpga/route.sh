#!/usr/bin/env bash
# Place, route and check a mapped LFCPNX-100 design. Never access the board.
set -euo pipefail
usage() {
    echo "Usage: $0 MAP_DIR NEW_ROUTE_DIR [--seed N] [--docker IMAGE [--license-file FILE]]"
}
if [[ ${1:-} == --help ]]; then usage; exit 0; fi
if (( $# < 2 )); then usage >&2; exit 2; fi
here=$(cd "$(dirname "$0")" && pwd -P)
src=$(cd "$1" && pwd -P)
out=$2
shift 2
seed=5
image=
license=
while (( $# )); do
    if (( $# < 2 )); then usage >&2; exit 2; fi
    case "$1" in
        --seed) seed=$2 ;;
        --docker) image=$2 ;;
        --license-file) license=$(realpath -e "$2") ;;
        *) usage >&2; exit 2 ;;
    esac
    shift 2
done
[[ "$seed" =~ ^[1-9][0-9]*$ ]] || { echo 'Expected a positive seed' >&2; exit 2; }
db=certuspro-nx/impl/dual_impl_map.udb
[[ -s "$src/$db" ]] && grep -Fxq 'MAP_PASS certuspro-nx' "$src/build.log" ||
    { echo "No completed map in $src" >&2; exit 1; }
(cd "$src"; sha256sum --check --quiet inputs.sha256)
if [[ -n "$license" ]]; then
    [[ -n "$image" && -f "$license" && -r "$license" ]] || { usage >&2; exit 2; }
fi
command -v python3 >/dev/null
if [[ -n "$image" ]]; then
    docker image inspect "$image" >/dev/null
else
    if [[ -n ${RADIANT_ROOT:-} ]]; then
        export FOUNDRY="$RADIANT_ROOT/ispfpga"
        export PATH="$FOUNDRY/bin/lin64:$RADIANT_ROOT/bin/lin64:$PATH"
        export LD_LIBRARY_PATH="$FOUNDRY/bin/lin64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    fi
    for tool in par timing drc bitgen; do
        command -v "$tool" >/dev/null || { echo "Missing Radiant tool $tool" >&2; exit 1; }
    done
fi
mkdir -p "$(dirname "$out")"
mkdir -- "$out"
out=$(cd "$out" && pwd -P)
mkdir -p "$out/$(dirname "$db")"
cp "$src/$db" "$out/$db"
run_tool() {
    if [[ -z "$image" ]]; then
        (cd "$out"; "$@")
    else
        local args=(--rm --pull never --network host --cpus 2 --memory 6g --memory-swap 6g
            --user "$(id -u):$(id -g)" --cap-drop ALL --entrypoint /bin/bash
            --env HOME=/tmp --env RADIANT_ROOT="${RADIANT_ROOT:-/opt/lattice/radiant/2026.1}"
            --volume "$out:/work" --workdir /work)
        if [[ -n "$license" ]]; then
            args+=(--volume "$license:/opt/lattice/license/license.dat:ro"
                   --env LM_LICENSE_FILE=/opt/lattice/license/license.dat)
        fi
        docker run "${args[@]}" "$image" -ec '
            export FOUNDRY="$RADIANT_ROOT/ispfpga"
            export PATH="$FOUNDRY/bin/lin64:$RADIANT_ROOT/bin/lin64:$PATH"
            export LD_LIBRARY_PATH="$FOUNDRY/bin/lin64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
            exec "$@"
        ' -- "$@"
    fi
}
run_tool par -w -t "$seed" -hos -cores 2 -hsp m "$db" routed.udb 2>&1 | tee "$out/par.log"
run_tool timing -sethld -v 30 -u 30 -endpoints 30 -nperend 1 \
    -sp 9_High-Performance_1.0V -hsp m -rpt routed.twr routed.udb
python3 "$here/check_timing.py" "$out"
run_tool drc routed.udb 2>&1 | tee "$out/drc.log"
grep -Fq 'drc returned with no errors or warnings' "$out/drc.log"
run_tool bitgen -w routed.udb 2>&1 | tee "$out/bitgen.log"
test -s "$out/routed.bit"
echo "Generated $out/routed.bit"
