"""Describe benefit of stronger correction conditional on texture in F probes.
No lookahead or feature extraction from frame 90 onward. Scores are on
coded output, separately from the final hardware deadline-aware runs.
"""
import json,csv,statistics
from pathlib import Path
here=Path(__file__).resolve().parent
features=list(csv.DictReader((here/'activity.csv').open()))
targets=['vmaf','neg','float_ssim']
def groups(score):
    return 'low' if score<2 else 'medium' if score<5 else 'high'
values={}
for scene in ['01','02']:
    for trial in ('base','r3_24_12_5','r3_32_16_5','r4_42_16_5'):
        path=here.parent/'sol'/'runs'/f'{trial}-90'/scene/'assessment.json'
        data=json.loads(path.read_text())
        p=data['held']
        assert data['stats']['n']==90 and all(len(p[t])==90 for t in targets)
        values[scene,trial]=p
with (here/'training.csv').open('w') as out:
    writer=csv.writer(out)
    writer.writerow(['scene','cap16_activity','sampled_frames','variant','delta_vmaf','delta_neg','delta_ssim'])
    for scene in ('01','02'):
        for group in ('low','medium','high','all'):
            ix=[int(r['frame']) for r in features if r['scene']==scene and
                (group=='all' or groups(float(r['cap16']))==group)]
            if len(ix)<3: continue
            ref=values[scene,'base']
            for mode in ('r3_24_12_5','r3_32_16_5','r4_42_16_5'):
                p=values[scene,mode]
                writer.writerow([scene,group,len(ix),mode,*[round(statistics.mean(p[k][j]-ref[k][j] for j in ix),5) for k in targets]])
