#!/bin/bash
# Run after successful mapping. Each independent container exits after timing.
set -euo pipefail
cd "$(dirname "$0")"
map=${1:-map}
python3 -B ../review/audit.py --map "build/$map" | tee "build/$map/audit-map.json"
for seed in 5 1 3 7; do
    ./route.sh "$map" "route$seed" "$seed"
done
