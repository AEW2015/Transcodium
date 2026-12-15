#!/usr/bin/env bash
# No camera, driver, vendor tool invocation or hardware access.
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ports=$(dirname "$here")
root=$(mktemp -d "${TMPDIR:-/tmp}/su65-regression.XXXXXXXX")
echo "Test stages $root"
settings=(--store bram192 --stage route --tiles 1 --fabric split --dct quality90g30)
python3 -B "$ports/prepare.py" "$root/camera" --mode paired-fast --read-window 1 "${settings[@]}"
python3 -B "$ports/prepare.py" "$root/replay" --mode replay --read-window 4 "${settings[@]}"
python3 -B -m unittest discover -s "$here/quality90/tests"
bash "$here/quality90/entropy/check.sh"
bash "$here/quality90/tests/run.sh" "$root/camera"
bash "$here/fastdma/test.sh" "$root/camera"
bash "$here/fastdma/prefetch.sh" "$root/camera"
bash "$here/quality90/replay/test.sh" "$root/replay"
echo SU65_REDUCED_PASS
