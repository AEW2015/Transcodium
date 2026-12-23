#!/bin/bash
# Only the destination stride differs for D. The additional 256 bytes
# after each source block keep the neutral fill from buffer construction.
set -euo pipefail
cd "$(dirname "$0")"
./build.sh D
mkdir -p ../../D/fast/build
cp pack.py ../../D/fast/pack.py
cp build/tiler640.so ../../D/fast/build/tiler.so
sha256sum ../../D/fast/pack.py ../../D/fast/build/tiler.so
