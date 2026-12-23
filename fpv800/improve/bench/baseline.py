"""Recheck previous complete source scenes, copy numerical summaries, and keep receipts relative to improve/."""
from results import *
for kind in ('sessions','hardware','scenes','summary','receiver','receiver_clips'):
    rows=read(ROOT/'again/results'/('final_'+kind+'.json'))
    if kind=='sessions':
        for r in rows:
            r['file']='../again/'+r['file']
            d=N/r['file']
            assert digest(d/'verified.json')==r['receipts']
            for k,h in read(d/'verified.json').items():assert digest(d/k)==h
            assert not (d/'stream.obu').exists()
    if kind=='hardware':
        for r in rows:assert digest(ROOT/r['route']/'routed.bit')==r['bitstream']
    report.write('base_'+kind,rows)
report.write('previous_camera',read(ROOT/'again/results/previous_camera.json'))
print('PASS reference pair and previous camera tables')
