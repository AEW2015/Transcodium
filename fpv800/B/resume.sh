#!/bin/bash
# Complete timing and bitgen if the Docker client detached during an
# otherwise successful place-and-route. Keep the truncated client log.
set -euo pipefail
cd "$(dirname "$0")"
map=$(realpath -e build/map2)
out=$(realpath -e "build/${1:?route2 or route2-s8}")
case "$out" in "$PWD/build/route2"|"$PWD/build/route2-s8") ;; *) exit 2;; esac
audit=../review/audit.py
db=certuspro-nx/impl/dual_impl_map.udb
test -s "$out/routed.udb"
test ! -e "$out/routed.bit"
test ! -e "$out/routed.twr"
cmp "$out/$db" "$map/$db"
(cd "$map"; sha256sum --check --quiet inputs.sha256)
grep -Fqx 'par done!' "$out/routed.par"
grep -Fqx 'PAR_SUMMARY::Run status = Completed' "$out/routed.par"
grep -Fqx 'PAR_SUMMARY::Number of unrouted conns = 0' "$out/routed.par"
grep -Fqx 'PAR_SUMMARY::Number of errors = 0' "$out/routed.par"
if ! grep -Fqx 'par done!' "$out/par.log"; then
    cp -n "$out/par.log" "$out/par-truncated.log"
    if grep -Fqx 'par done!' "$out/par-captured.log"; then
        cp "$out/par-captured.log" "$out/par.log"
        echo 'par.log recovered from Docker logs after client detachment.' > "$out/par-provenance.txt"
    else
        cp "$out/routed.par" "$out/par.log"
        echo 'par.log is a copy of native routed.par after client detachment.' > "$out/par-provenance.txt"
    fi
fi
run() {
    docker run --rm --pull never --network host --cpus 2 --memory 6g --memory-swap 6g \
        --user "$(id -u):$(id -g)" --cap-drop ALL --entrypoint /bin/bash \
        --env HOME=/tmp --env LM_LICENSE_FILE=/opt/lattice/license/license.dat \
        --volume "$HOME/lattice/lic.dat:/opt/lattice/license/license.dat:ro" \
        --volume "$out:/work" --workdir /work lattice-radiant-2026.1:latest -ec '
            export FOUNDRY=/opt/lattice/radiant/2026.1/ispfpga
            export PATH="$FOUNDRY/bin/lin64:$PATH"
            export LD_LIBRARY_PATH="$FOUNDRY/bin/lin64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
            exec "$@"
        ' -- "$@"
}
run timing -dump_cdc -dump_uncovered -sethld -v 30 -u 30 -endpoints 100000 -nperend 1 \
    -sp 9_High-Performance_1.0V -hsp m -rpt routed.twr routed.udb 2>&1 | tee "$out/timing.log"
python3 -B "$audit" "$out" --map "$map" --before-drc | tee "$out/audit-sta.json"
run drc routed.udb 2>&1 | tee "$out/drc.log"
grep -Fq "drc returned with no errors or warnings" "$out/drc.log"
run bitgen -w routed.udb 2>&1 | tee "$out/bitgen.log"
python3 -B "$audit" "$out" --map "$map" | tee "$out/audit.json"
sha256sum "$out/routed.bit"
