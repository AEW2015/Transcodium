"""Browser explorer from independently decoded modes. No video reconstruction."""
from pathlib import Path
import base64,csv,hashlib,json,numpy as np
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1];OUT=ROOT/'E/results'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
cases={(v['group'],v['scene']):v for v in json.loads((OUT/'scenes.json').read_text()) if v['height']==480}
movies={}; sample=[]
for source,group in [('baseline','boardE'),('baseline','boardF'),('finalists','boardF-mv9')]:
    folder=HERE/'mv/results'/source
    proof=json.loads((folder/'manifest.json').read_text())
    p=folder/'scenes.csv'
    assert sha(p)==proof['csv_sha256'][p.name]
    clips=[v for v in csv.DictReader(p.open()) if v['group']==group and v['height']=='480' and v['scene']!='cam']
    assert len(clips)==16
    for r in clips:
        i=r['scene']
        v=cases[group,i]
        assert v['stream_sha256']==r['obu_sha256']
        assert v['native_sha256']==cases['boardE',i]['native_sha256']
        with np.load(folder/r['raster'],allow_pickle=False) as f:g=f['codes']
        assert g.shape==(30,32,56) and g.dtype==np.uint8 and hashlib.sha256(g).hexdigest()==r['raster_sha256']
        a=g[:,:30,:54].copy()
        assert not a[0].any() and (a[1:]&32).all() and int(((a&15)>0).sum())==int(r['visible_nonzero_mv_blocks'])
        movies.setdefault(i,dict(name=v['video'],layers=[]))['layers'].append(base64.b64encode(a).decode())
        if i=='01':sample.append(a[15].tolist())
assert len(movies)==16 and all(len(v['layers'])==3 for v in movies.values())
template=(HERE/'modes.html').read_text()
payload=json.dumps(movies,separators=(',',':'),ensure_ascii=True).replace('<',r'\u003c')
(OUT/'motion.html').write_text(template.replace('/*MOVIES*/{}',payload))
(OUT/'field.json').write_text(json.dumps(sample))
