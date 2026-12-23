#!/bin/bash
set -euo pipefail
./build.sh F0 F32 F64 &
pid=$!
trap 'wait "$pid"' EXIT
./build.sh H0 H32 H64
