#!/usr/bin/env bash
# Rebuild only from captured records. No FPGA or camera access.
set -euo pipefail
cd "$(dirname "$0")/../.."
PY="${PY:-$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python}"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
"$PY" -B again/bench/test.py
"$PY" -B again/bench/limit.py
"$PY" -B next/bench/results.py price priceF priceH --screen
cp next/results/price_* again/results/
"$PY" -B - <<'PY'
import csv,json
from pathlib import Path
folder=Path('again/results')
src=Path('next/results')
for kind in ('sessions','hardware','scenes','summary','camera'):
    values=json.loads((src/('final_'+kind+'.json')).read_text())
    stem='previous_camera' if kind=='camera' else 'base_'+kind
    if kind=='sessions':
        for row in values:row['file']='../next/'+row['file']
    (folder/(stem+'.json')).write_text(json.dumps(values,indent=1,allow_nan=False)+'\n')
    with (folder/(stem+'.csv')).open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in values for k in r)))
        w.writeheader()
        w.writerows(values)
PY
"$PY" -B again/bench/results.py filter filterF filterH --screen
"$PY" -B again/bench/results.py vector vectorF vectorH --screen
"$PY" -B again/bench/results.py shortH shortH --screen
"$PY" -B again/bench/results.py transit transitH
"$PY" -B again/bench/receiver_report.py transit
"$PY" -B again/bench/results.py final focusF focusH
"$PY" -B again/bench/receiver_report.py final
"$PY" -B again/bench/routes.py
python3 -B again/bench/lineage.py
"$PY" -B again/bench/check.py
"$PY" -B again/bench/capacity.py
python3 -B again/bench/charts.py
python3 -B again/bench/radar.py
"$PY" -B again/bench/book.py
"$PY" -B again/bench/package.py
