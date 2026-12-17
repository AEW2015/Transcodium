#!/usr/bin/env bash
# Set the same Python environment and asset directory as the paired simulation.
set -euo pipefail
here=$(dirname "$(realpath "$0")")
export here
export build=$(realpath "$1") inputs=$(realpath "$2") controls=$(realpath "$3")
export out=$(realpath -m "$4") n=${5:-8}
mkdir -p "$out"
for mode in uv136 uv152 trim detail pilot small_dc half neutral; do
    for name in rockies-fast town coast-slow rockies-slow coast-fast; do
        printf '%s %s\n' "$name" "$mode"
    done
done | xargs -r -P "${JOBS:-2}" -n2 bash -ec '
    log="$out/$1-$2.log"
    python3 -B "$here/run.py" "$build" "$inputs" "$controls" "$out" "$1" "$2" "$n" > "$log" 2>&1 || { tail -15 "$log"; exit 255; }
    tail -1 "$log"
' run
