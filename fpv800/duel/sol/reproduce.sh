#!/bin/bash
# CPU-only. Reuse the frozen local binaries for this measurement record.
# In a fresh copy, build first via bash detail.sh && bash build.sh.
set -euo pipefail
cd "$(dirname "$0")"
py="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
sha256sum --check build/binary.sha256 build/driver.sha256
(cd build/rtl; sha256sum --check --quiet ../sources.sha256)
if [[ -e receipt.json ]]; then
    echo 'Existing archive detected. Replaying the lightweight receipt checks only.'
    "$py" -B verify.py
    exit 0
fi
clips=01,02,03,04,05,06,07,08,09,10,11,12,13,14,15,16
"$py" -B profile_filter.py
for variant in base final; do
    nice -n 10 "$py" -B trial.py 90 "$clips" "$variant"
    nice -n 10 "$py" -B assess.py 90 "$clips" "$variant" --tasks --name "$variant"
done
nice -n 10 "$py" -B requester.py
"$py" -B report.py
"$py" -B verify.py
