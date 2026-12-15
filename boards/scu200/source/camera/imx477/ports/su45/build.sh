#!/usr/bin/env bash
# Standalone SU45P only. Use ../../build-su45.sh for the SCU200 diagnostic.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
action=${1:-route}
case "$action" in
    stage|ip|route) ;;
    *) echo "Usage: $0 [stage|ip|route]" >&2; exit 2 ;;
esac
mkdir -p "$here/../../build/ports"
out=$(mktemp -d "$here/../../build/ports/su45.XXXXXXXX")
cd "$out"
echo "SU45P output $PWD"
python3 -B "$here/stage.py" camera
cd camera
sha256sum --quiet -c source.sha256
echo "SU45_STAGE_OK $PWD"
[[ $action != stage ]] || exit 0

vivado=${VIVADO_HOST_PATH:+$VIVADO_HOST_PATH/bin/}vivado
"$vivado" -mode batch -notrace -nojournal -log ip.log -source ip.tcl | tee ip-launcher.log
grep -q '^SU45_IP_OK' ip-launcher.log
for name in policy.sv block_cutoff.sv anchor_store.sv; do
    grep -Fq "/rtl/$name" project/camera.xpr || { echo "Missing RTL in camera.xpr: $name" >&2; exit 1; }
done
[[ $action != ip ]] || exit 0
sha256sum --quiet -c source.sha256
"$vivado" -mode batch -notrace -nojournal -log route.log -source route.tcl | tee route-launcher.log
grep -q '^SU45_ROUTE_OK' route-launcher.log
sha256sum --quiet -c source.sha256
python3 -B "$here/check.py" .
sha256sum su45_camera.pdi su45_camera.ltx source.sha256 resources.json hierarchy.rpt timing.rpt route_status.rpt >image.sha256
echo "SU45_BUILD_PASS $PWD/su45_camera.pdi"
