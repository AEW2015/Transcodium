#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
tmp="$(mktemp -d "$PWD/sim.XXXXXXXX")"
trap 'rm -rf -- "$tmp"' EXIT
python3 -B prepare.py "$tmp"
(cd "$tmp" && sha256sum *.sv test.cpp >inputs.sha256)
docker run --rm --pull never --network none --memory 580m --memory-swap 580m --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$tmp,destination=/out" \
    --entrypoint /bin/bash -w /out cpnx-rtl-cosim:26.04 -ec '
nice -n 15 verilator --cc --exe --build -j 1 --top-module compare --Mdir /out/obj \
    -Wno-TIMESCALEMOD -Wno-WIDTH *.sv /out/test.cpp >/out/verilate.log 2>&1 || { tail -60 /out/verilate.log; exit 1; }
nice -n 15 /out/obj/Vcompare' >"$tmp/tests.csv" || { cat "$tmp/tests.csv"; exit 1; }
(cd "$tmp" && sha256sum --check --quiet inputs.sha256)
cp "$tmp/"{sources.json,tests.csv,inputs.sha256} .
cat tests.csv
