#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'USAGE'
Usage:
  fpga/build.sh preflight --ip-dir DIR [--clocks FILE] [--pdc FILE]
  fpga/build.sh map --ip-dir DIR [--out NEW_DIR] [--clocks FILE] [--pdc FILE]
                   [--docker IMAGE [--license-file FILE]]

DIR must contain locally generated pcie_ep.sv and pll_250.sv.
Native mode uses RADIANT_ROOT or finds radiantc on PATH.
Docker mode uses a locally installed image and RADIANT_ROOT in the image
(default /opt/lattice/radiant/2026.1). No downloads or hardware operations.
USAGE
}

die() { printf 'build: %s\n' "$*" >&2; exit 1; }
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
rtl="$here/../rtl"
action=${1:---help}
case "$action" in
    -h|--help) usage; exit ;;
    preflight|map) shift ;;
    *) usage >&2; exit 2 ;;
esac

ip_dir=
out="$here/../build/map"
clocks="$here/clocks.ldc"
pdc="$rtl/bridge.pdc"
image=
license=
while (( $# )); do
    [[ $# -ge 2 && -n $2 ]] || die "missing argument to $1"
    case "$1" in
        --ip-dir) ip_dir=$2 ;;
        --out) out=$2 ;;
        --clocks) clocks=$2 ;;
        --pdc) pdc=$2 ;;
        --docker) image=$2 ;;
        --license-file) license=$2 ;;
        *) die "unknown option $1" ;;
    esac
    shift 2
done

[[ -n "$ip_dir" && -d "$ip_dir" ]] || die 'supply --ip-dir with local generated IP'
[[ -z "$license" || -n "$image" ]] || die 'use the native Radiant license environment outside Docker'
for module in pcie_ep pll_250; do
    input="$ip_dir/$module.sv"
    [[ -f "$input" && -r "$input" && -s "$input" ]] || die "missing generated $input"
    # The wrapper must have the expected name. This check does not validate
    # IP configuration, license, timing, or payload interfaces.
    grep -Eq "(^|[[:space:]])module[[:space:]]+$module([[:space:]#(]|$)" "$input" ||
        die "expected module $module in $input"
done
if [[ -n "$license" ]]; then
    [[ -f "$license" && -r "$license" && -s "$license" ]] || die "cannot read license file $license"
fi

sources=(board_top.sv bridge_top.sv dma_bench_wide.sv pll_250.sv pcie_ep.sv
         dma_bar.sv dma_bench.sv tlp_gearbox.sv)
while IFS= read -r source || [[ -n "$source" ]]; do
    [[ -n "$source" ]] || continue
    [[ "$source" =~ ^[A-Za-z0-9_]+\.sv$ ]] || die "invalid rtl.f entry: $source"
    [[ " ${sources[*]} " != *" $source "* ]] || die "duplicate rtl.f entry: $source"
    sources+=("$source")
done < "$rtl/rtl.f"
for source in "${sources[@]}"; do
    case "$source" in
        pll_250.sv|pcie_ep.sv) continue ;;
    esac
    [[ -f "$rtl/$source" && -r "$rtl/$source" && -s "$rtl/$source" ]] ||
        die "missing RTL: $source"
done
for input in "$clocks" "$pdc"; do
    [[ -f "$input" && -r "$input" && -s "$input" ]] || die "missing constraint file: $input"
done

printf 'Inputs ready: %d SystemVerilog sources for bridge_top_x4; primary clock LDC and board PDC.\n' "${#sources[@]}"
if [[ "$action" == preflight ]]; then
    exit
fi

if [[ -n "$image" ]]; then
    command -v docker >/dev/null || die 'Docker is required for --docker'
    docker image inspect "$image" >/dev/null || die "cannot access local Docker image $image"
    radiant_root=${RADIANT_ROOT:-/opt/lattice/radiant/2026.1}
else
    if [[ -n "${RADIANT_ROOT:-}" ]]; then
        radiant_root=$(cd -- "$RADIANT_ROOT" && pwd -P) || die 'invalid RADIANT_ROOT'
    else
        radiantc=$(command -v radiantc) || die 'set RADIANT_ROOT or put radiantc on PATH'
        radiantc=$(realpath -- "$radiantc")
        radiant_root=$(dirname -- "$(dirname -- "$(dirname -- "$radiantc")")")
    fi
    for tool in radiantc synpwrap; do
        [[ -x "$radiant_root/bin/lin64/$tool" ]] || die "Radiant tool not found: $tool"
    done
    for tool in postsyn map; do
        [[ -x "$radiant_root/ispfpga/bin/lin64/$tool" ]] || die "Radiant backend tool not found: $tool"
    done
fi

[[ ! -e "$out" && ! -L "$out" ]] || die "output already exists: $out"
mkdir -p -- "$(dirname -- "$out")"
mkdir -- "$out"
out=$(cd -- "$out" && pwd -P)
mkdir -- "$out/inputs"
for source in "${sources[@]}"; do
    case "$source" in
        pll_250.sv|pcie_ep.sv) input="$ip_dir/$source" ;;
        *) input="$rtl/$source" ;;
    esac
    cp -- "$input" "$out/inputs/$source"
done
cp -- "$clocks" "$out/inputs/clocks.ldc"
cp -- "$pdc" "$out/inputs/bridge.pdc"
cp -- "$here/map.tcl" "$out/map.tcl"
printf '%s\n' "${sources[@]}" > "$out/inputs/sources.f"
(cd "$out"; sha256sum map.tcl inputs/* > inputs.sha256)
printf 'Build directory: %s\n' "$out"

if [[ -n "$image" ]]; then
    docker_args=(run --rm --pull never --network host --cpus 2 --memory 4g --memory-swap 4g
                 --cap-drop ALL --user "$(id -u):$(id -g)" --entrypoint /bin/bash
                 --env HOME=/tmp --env RADIANT_ROOT="$radiant_root"
                 --volume "$out:/work" --workdir /work)
    if [[ ${FPV800_PIN_CPUS:-0} == 1 ]]; then
        docker_args+=(--cpuset-cpus 0-5,8-13)
    fi
    if [[ -n "$license" ]]; then
        docker_args+=(--volume "$(realpath -- "$license"):/opt/lattice/license/license.dat:ro"
                      --env LM_LICENSE_FILE=/opt/lattice/license/license.dat)
    fi
    docker "${docker_args[@]}" "$image" -ec '
        trap '"'"'if [ -r /sys/fs/cgroup/memory.peak ]; then cat /sys/fs/cgroup/memory.peak > memory.peak; fi'"'"' EXIT
        "$RADIANT_ROOT/bin/lin64/radiantc" map.tcl
    ' 2>&1 | tee "$out/build.log"
else
    (cd "$out"; RADIANT_ROOT="$radiant_root" "$radiant_root/bin/lin64/radiantc" map.tcl) 2>&1 |
        tee "$out/build.log"
fi

grep -Fxq 'MAP_PASS certuspro-nx' "$out/build.log" &&
    [[ -s "$out/certuspro-nx/impl/dual_impl_map.udb" && -s "$out/certuspro-nx/impl/dual_impl_map.hrr" ]] ||
    die "map success marker or outputs missing; see $out/build.log"
(cd "$out"; sha256sum --check --quiet inputs.sha256)
