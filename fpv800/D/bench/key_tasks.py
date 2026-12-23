"""Sample multiple positions so the middle tick never decides the whole policy comparison."""
from pathlib import Path
import sys,json,os,multiprocessing as mp,hashlib
from concurrent.futures import ProcessPoolExecutor,as_completed
root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root))
from D.bench.key_measure import GROUPS,SCENES,SIZE,E,decode,jread,out,savecsv,np
from vision.score import score,summarize
starts=[2,7,12,15,19]
def scene(i):
    rows=[]
    f=E/'boardD/D-480p30'/i
    ref=np.memmap(jread(f/'encode.json')['source'],np.uint8,'r',shape=(30,SIZE))
    digest=hashlib.sha256(ref).hexdigest()
    for group,label in GROUPS.items():
        d=E/group/'D-480p30'/i
        m=jread(d/'encode.json')
        assert not m['live'] and m['start']==0 and m['source_frames']==list(range(30))
        assert digest==jread(f/'score.json')['src_sha256']
        rec=np.frombuffer(decode(d/'stream.obu',854,480),np.uint8).reshape(30,SIZE)
        assert hashlib.sha256((d/'stream.obu').read_bytes()).hexdigest()==m['obu_sha256']
        for start in starts:
            row=score(ref,rec,frames=[start],steps=10,psm=6 if i=='16' else 11)
            if start==15 and (d/'score.json').exists():
                assert all(k==jread(d/'score.json')[q] for q,k in row.items()),(d,row)
            rows.append(dict(scene=i,label=label,group=group,first=start,starts_key=start in m['keys'],**row))
    return rows
def main():
    results=[]
    with ProcessPoolExecutor(6,mp_context=mp.get_context('spawn')) as p:
        for future in as_completed([p.submit(scene,x) for x in list(SCENES)[:-1]]):
            q=future.result()
            results+=q
            print(q[0]['scene'],len(results),flush=True)
    results.sort(key=lambda r:(r['scene'],r['group'],r['first']))
    assert len(results)==400
    totals=[]
    for g,name in GROUPS.items():
        for desc,ids in [('All 16',list(SCENES)[:-1]),('POV',list(SCENES)[:4])]:
            z=[r for r in results if r['scene'] in ids and r['group']==g]
            totals.append(dict(group=g,label=name,scope=desc,**summarize(z)))
            print(name,desc,*[totals[-1][k] for k in ('track_match','track_ref','object_match','object_ref','word_match','word_ref')])
    savecsv(out/'task-windows.csv',results)
    savecsv(out/'key-tasks.csv',totals)
    (out/'key-tasks.json').write_text(json.dumps(totals,indent=1))
if __name__=='__main__':main()
