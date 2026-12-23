"""Validate compact records and emit only like-for-like comparisons."""
from pathlib import Path
import csv, json
from hashlib import sha256
from summary import stats,HERE
from stage import MODES

out=HERE/'results'
def validate(d):
    n=int(d.name.split('-')[-1])
    assert n in (3,30,90)
    for scene in ('01','02'):
        p=d/scene
        r=json.loads((p/'encode.json').read_text())
        assert r['scene']==scene and r['pictures']==n
        assert r['gain']==1 and r['aq']==15
        build=d.name.split('-')[0]
        assert d.name==f"{build}-p{r['mode']}c{r['cost']}-{n:02}"
        assert (HERE/'build'/build/'binary.sha256').read_text().split()[0]==r['core']
        assert r['decoders']==['libdav1d','libaom-av1']
        assert sha256((p/'frames.csv').read_bytes()).hexdigest()==r['csv']
        rows=list(csv.DictReader((p/'frames.csv').read_text().splitlines()))
        assert len(rows)==n
        c,o,h,omit=MODES[r['mode']]
        sizes=[]
        for i,row in enumerate(rows):
            assert int(row['frame'])==i and int(row['cost'])==r['cost']
            assert int(row['funds'])==c*640+o*980+h*172
            assert int(row['omitted'])==172*int(omit)
            assert int(row['searches'])==1792*(1-int(row['key']))
            assert int(row['columns'])==144*int(row['searches'])
            sizes.append(int(row['bytes']))
            if i>=29:assert int(row['rolling_30'])==sum(sizes[-30:])<=100000
        assert max(sizes)==r['stats']['max_bytes']<=3333

def write(path,rows):
    with path.open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
if __name__=='__main__':
    trials=sorted(d for d in out.iterdir() if d.is_dir() and d.name.endswith(('03','30','90')))
    for d in trials:validate(d)
    write(out/'paired.csv',[stats(d) for d in trials])
    write(out/'scenes.csv',[stats(d,[s]) for d in trials for s in ('01','02')])
    print('Validated',len(trials)*2,'flight records')
