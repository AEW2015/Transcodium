#!/bin/bash
# Launch place-and-route and expanded timing in a self-contained container.
# The caller can disconnect. finish.sh verifies signoff before generating bits.
set -euo pipefail
cd "/home/lori/Transcodium-CertusPro-AV1/fpv800/H"
map=$(realpath -e "build/${1:-map}")
out="$PWD/build/${2:-route5}"
seed="${3:-5}"
[[ $seed =~ ^[1-9][0-9]*$ ]]
[[ $out =~ ^"$PWD/build/"[[:alnum:]_-]+$ ]]
db=certuspro-nx/impl/dual_impl_map.udb
test -s "$map/$db"
python3 -B ../next/bench/audit.py --map "$map" >/dev/null
(cd "$map" && sha256sum --check --quiet inputs.sha256)
mkdir "$out"
mkdir -p "$out/$(dirname "$db")"
cp "$map/$db" "$out/$db"
printf '%s\n' "$seed" >"$out/seed"
cp "build/route63/routed.udb" "$out/reference.udb"
sha256sum "$out/reference.udb" >"$out/reference.sha256"
docker run --detach --rm --pull never --network host --cpus 2 --memory 5g --memory-swap 5g \
    --user "$(id -u):$(id -g)" --cap-drop ALL --entrypoint /bin/bash \
    --env HOME=/tmp --env LM_LICENSE_FILE=/opt/lattice/license/license.dat \
    --volume "$HOME/lattice/lic.dat:/opt/lattice/license/license.dat:ro" \
    --volume "$out:/work" --workdir /work lattice-radiant-2026.1:latest -ec '
        set -o pipefail
        exec >launch.log 2>&1
        trap '\''echo $? >route.status'\'' EXIT
        export FOUNDRY=/opt/lattice/radiant/2026.1/ispfpga
        export PATH="$FOUNDRY/bin/lin64:$PATH"
        export LD_LIBRARY_PATH="$FOUNDRY/bin/lin64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
        par -w -ref reference.udb -t "$1" -hos -cores 2 -hsp m "$2" routed.udb >par.log 2>&1
        timing -dump_cdc -dump_uncovered -sethld -v 30 -u 30 -endpoints 100000 -nperend 1 \
            -sp 9_High-Performance_1.0V -hsp m -rpt routed.twr routed.udb >timing.log 2>&1
    ' -- "$seed" "$db" | tee "$out/container.id"
