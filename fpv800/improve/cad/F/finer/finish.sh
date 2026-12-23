#!/bin/bash
# Generate bits after a successful route, expanded timing and map audit.
set -euo pipefail
cd "/home/lori/Transcodium-CertusPro-AV1/fpv800/F"
map_dir=${1:-build/map}
route_dir=${2:-build/route5}
route=$(realpath "$route_dir")
test ! -e "$route/routed.bit"
grep -Fxq '0' "$route/route.status"
grep -Fxq 'par done!' "$route/routed.par"
grep -Fxq 'par done!' "$route/par.log"
audit=../improve/bench/finecheck.py
python3 -B "$audit" "$route" --map "$map_dir" --before-drc | tee "$route/audit-sta.json"
docker run --rm --pull never --network host --cpuset-cpus 0-5,8-13 --cpus 2 --memory 6g --memory-swap 6g \
  --user "$(id -u):$(id -g)" --cap-drop ALL --entrypoint /bin/bash \
  --env HOME=/tmp --env LM_LICENSE_FILE=/opt/lattice/license/license.dat \
  --volume "$HOME/lattice/lic.dat:/opt/lattice/license/license.dat:ro" \
  --volume "$route:/work" --workdir /work lattice-radiant-2026.1:latest -ec '
    set -o pipefail
    export FOUNDRY=/opt/lattice/radiant/2026.1/ispfpga
    export PATH="$FOUNDRY/bin/lin64:$PATH"
    export LD_LIBRARY_PATH="$FOUNDRY/bin/lin64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    drc routed.udb 2>&1 | tee drc.log
    grep -Fq "drc returned with no errors or warnings" drc.log
    bitgen -w routed.udb 2>&1 | tee bitgen.log
    test -s routed.bit'
python3 -B "$audit" "$route" --map "$map_dir" | tee "$route/audit.json"
(cd "$route" && sha256sum routed.bit | tee SHA256SUMS)
