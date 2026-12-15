#!/usr/bin/env bash
# SCU200 Rev B diagnostic only. The standalone build is ports/su45/build.sh.
set -euo pipefail
camera=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
paired="$camera/ports/su45/paired"
action=${1:-wire}
if (( $# > 1 )) || [[ ! $action =~ ^(stage|wire|route)$ ]]; then
    echo "Usage: $0 [stage|wire|route]" >&2
    exit 2
fi
mkdir -p "$camera/build/ports"
out=$(mktemp -d "$camera/build/ports/candidate.XXXXXXXX")
echo "Candidate $out"
python3 -B "$paired/prepare.py" "$out"
cd "$out"
# The wire step adds the two board modules and example constraints locally.
manifest() {
    find camera rtl host platform *.tcl *.txt -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > source.sha256
    sha256sum --quiet -c source.sha256
}
manifest
echo "CAM6_STAGE_OK $out"
[[ $action != stage ]] || exit 0

vivado=${VIVADO_HOST_PATH:+$VIVADO_HOST_PATH/bin/}vivado
export SCU200_PCIE_GEN=3
templates="$camera/../../vivado/pcie"
work="$out/work/vivado-prores.stream"
mkdir -p "$work/pcie" "$work/codec"
(
    cd "$work"
    "$vivado" -mode batch -notrace -nojournal -log generate.log \
        -source "$templates/generate.tcl" -tclargs "$work/pcie"
    "$vivado" -mode batch -notrace -nojournal -log implement.log \
        -source "$templates/implement.tcl" -tclargs "$work/pcie" "$out/platform/pcie.xdc"
)
python3 -B "$paired/wire.py" "$work/pcie" "$out"
sha256sum --quiet -c source.sha256
manifest
echo "CAM6_WIRE_OK $out"
[[ $action != wire ]] || exit 0

cd "$work/codec"
for step in ip route; do
    "$vivado" -mode batch -notrace -nojournal -log "$step.log" -source "../../../$step.tcl" |
        tee "$step-launcher.log"
    if [[ $step == ip ]]; then grep -q '^STREAM_IP_OK' ip-launcher.log; fi
done
grep -q '^STREAM_PAIRED_ROUTE_OK' route-launcher.log
(cd "$out" && sha256sum --quiet -c source.sha256)
python3 -B "$camera/ports/budget.py" hierarchy.rpt --paired-stream --json "$out/resources.json"
python3 -B - "$out/resources.json" <<'PY'
import json
from pathlib import Path
import sys

result = json.loads(Path(sys.argv[1]).read_text())
if (result["part"] != "xcsu200p-sbva1024-2-e" or result["top"] != "xilinx_pcie4_uscale_ep"
        or not result["route"]["passed"]):
    raise SystemExit("Unexpected SCU200 design or incomplete timing and routing")
PY
sha256sum codec_shell.pdi codec_shell.ltx timing.rpt hierarchy.rpt route_status.rpt > codec_shell.sha256
echo "CAM6_BUILD_PASS $PWD/codec_shell.pdi"
