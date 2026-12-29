#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build
docker run --rm --pull never --network none --cap-drop ALL --cpus 3 --memory 3g \
 --user "$(id -u):$(id -g)" -v "$PWD:/src:ro" -v "$PWD/build:/src/build" -w /src \
 --entrypoint /bin/bash "${IMAGE:-cpnx-rtl-cosim:26.04}" -ec 'verilator --version; ./build.sh guard; ./build.sh foil; ./build.sh half2; ./build.sh coast2'
