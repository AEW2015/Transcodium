"""Replay the previous independent stress and dual-decoder validator against the H11 pilot core."""
import sys,json
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[1]/'improve/sol'))
import hcheck
hcheck.HERE=HERE
(HERE/'results').mkdir(exist_ok=True)
for scene in sys.argv[1:] or ('stress','01','02'):
    hcheck.inspect(scene,5)
    v=json.loads((HERE/'results'/f'H11-{scene}.json').read_text())
    print(scene,'budget records',[(x['budget'],x['step'],x['target'],x['bytes'])for x in v['records'].values()])
