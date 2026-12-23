#!/bin/bash
# Finish if the old absolute coverage percentage is unsuitable after removing
# three encoders. Audit the exact uncovered connections and timing constraints.
set -euo pipefail
cd "$(dirname "$0")"
map_dir=${1:-build/map}
route_dir=${2:-build/route}
route=$(realpath "$route_dir")
test ! -e "$route/routed.bit"
audit=../review/audit.py
python3 -B "$audit" "$route" --map "$map_dir" --before-drc | tee "$route/audit-sta.json"
docker run --rm --pull never --network host --cpus 2 --memory 6g --memory-swap 6g \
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
