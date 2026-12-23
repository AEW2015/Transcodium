#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
./build.sh F64_sol &
pid=$!
./build.sh H64_sol
wait "$pid"
