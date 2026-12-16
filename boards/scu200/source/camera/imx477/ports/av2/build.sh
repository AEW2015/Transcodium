#!/usr/bin/env bash
# The SCU200-only diagnostic is a separate project. Neither build programs hardware.
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
if (( $# != 2 )) || [[ ! $1 =~ ^(su45|scu200|dual|(motion|burst|detail|adaptive)(45)?)$ || ! $2 =~ ^(stage|ip|route)$ ]]; then
    echo "Usage: $0 su45|scu200|dual|motion|motion45|burst|burst45|detail|detail45|adaptive|adaptive45 stage|ip|route" >&2
    exit 2
fi
target=$1
flow=$here
profile=()
if [[ $target == motion* || $target == burst* || $target == detail* || $target == adaptive* ]]; then
    profile=("--${target%45}")
    if [[ $target != *45 ]]; then target=dual; else target=su45; fi
fi
if [[ $target == dual ]]; then
    flow="$here/../dual"
    target=scu200
fi
action=$2
camera=$(realpath "$here/../..")
mkdir -p "$camera/build/ports"
out=$(mktemp -d "$camera/build/ports/${flow##*/}.$target.XXXXXXXX")
echo "AV2 output $out"
python3 -B "$flow/stage.py" "$target" "$out" "${profile[@]}"
cd "$out"
# At this point every staged file is a source. Newly wired PCIe files are
# added separately so none of the existing inputs silently change.
find . -type f ! -name source.sha256 -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > source.sha256
sha256sum --quiet -c source.sha256
echo "AV2_STAGE_OK $out"
[[ $action != stage ]] || exit 0

vivado=${VIVADO_HOST_PATH:+$VIVADO_HOST_PATH/bin/}vivado
"$vivado" -version > version.log
grep -Eq '[Vv]ivado v2026\.2([^0-9]|$)' version.log || { cat version.log >&2; exit 1; }
run_vivado() {
    local name=$1
    shift
    "$vivado" -mode batch -notrace -nojournal -log "$name.log" "$@" | tee "$name-launcher.log"
}
if [[ $target == scu200 ]]; then
    export SCU200_PCIE_GEN=3
    templates="$camera/../../vivado/pcie"
    work="$out/work/vivado-prores.stream"
    mkdir -p "$work/pcie" "$work/codec"
    (
        cd "$work"
        run_vivado generate -source "$templates/generate.tcl" -tclargs "$work/pcie"
        run_vivado implement -source "$templates/implement.tcl" -tclargs "$work/pcie" "$out/platform/pcie.xdc"
    )
    python3 -B "$here/../su45/paired/wire.py" "$work/pcie" "$out"
    sha256sum --quiet -c source.sha256
    sha256sum platform/{example-common.xdc,pcie_app_codec_board.v,pcie_codec_board_top.v} >> source.sha256
    cd "$work/codec"
    project=project/endpoints.xpr
    ip_ok=STREAM_IP_OK
    route_ok=STREAM_PAIRED_ROUTE_OK
else
    project=project/camera.xpr
    ip_ok=SU45_IP_OK
    route_ok=SU45_ROUTE_OK
fi
run_vivado ip -source "$out/ip.tcl"
grep -q "^$ip_ok" ip-launcher.log
for file in "$out"/rtl/*.sv; do
    grep -Fq "/rtl/${file##*/}" "$project" || { echo "Missing RTL $file in $project" >&2; exit 1; }
done
(cd "$out" && sha256sum --quiet -c source.sha256)
echo "AV2_IP_OK $out"
[[ $action != ip ]] || exit 0
run_vivado route -source "$out/route.tcl"
grep -q "^$route_ok" route-launcher.log
grep -q '^AV2_CODEC_CLOCK ' route-launcher.log
cd "$out"
sha256sum --quiet -c source.sha256
python3 -B "$here/check.py" "$out"
echo "AV2_BUILD_PASS $out"
