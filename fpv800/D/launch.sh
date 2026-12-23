#!/bin/bash
# Run after successful mapping. Each independent container exits after timing.
set -euo pipefail
cd "$(dirname "$0")"
map=${1:-map}
python3 -B ../review/audit.py --map "build/$map" | tee "build/$map/audit-map.json"
python3 -B - "$map" <<'PYTHON'
import sys
from report import BUILD,HERE,same_core,settings
mapping = BUILD/sys.argv[1]
print(same_core(mapping,HERE.parent/'C/build/map'))
settings(mapping)
PYTHON
for seed in 5 1 3 7; do
    ./route.sh "$map" "route$seed" "$seed"
done
