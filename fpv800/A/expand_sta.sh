#!/bin/bash
# Refresh STA on an existing routed database. Original reports are retained.
set -euo pipefail
cd "$(dirname "$0")"
route=$(realpath "${1:-build/route}")
test -s "$route/routed.udb"
grep -Fqx 'PAR_SUMMARY::Number of unrouted conns = 0' "$route/par.log"
work=$(mktemp -d "$route/expanded.XXXXXX")
cp "$route/routed.udb" "$work/"
docker run --rm --pull never --network host --cpus 2 --memory 6g --memory-swap 6g \
  --user "$(id -u):$(id -g)" --cap-drop ALL --entrypoint /bin/bash \
  --env HOME=/tmp --env LM_LICENSE_FILE=/opt/lattice/license/license.dat \
  --volume "$HOME/lattice/lic.dat:/opt/lattice/license/license.dat:ro" \
  --volume "$work:/work" --workdir /work lattice-radiant-2026.1:latest -ec '
    set -o pipefail
    export FOUNDRY=/opt/lattice/radiant/2026.1/ispfpga
    export PATH="$FOUNDRY/bin/lin64:$PATH"
    export LD_LIBRARY_PATH="$FOUNDRY/bin/lin64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    timing -dump_cdc -dump_uncovered -sethld -v 30 -u 30 -endpoints 100000 -nperend 1 \
      -sp 9_High-Performance_1.0V -hsp m -rpt routed.twr routed.udb 2>&1 | tee timing.log'
cmp "$route/routed.udb" "$work/routed.udb"
mkdir "$work/original"
for name in routed.twr timing.log cdcRegisters.log uncoveredConn.log; do
    test -s "$work/$name"
    if [[ -e "$route/$name" ]]; then cp "$route/$name" "$work/original/"; fi
    cp "$work/$name" "$route/"
done
