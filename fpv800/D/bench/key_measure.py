"""Measure intact FPGA streams and the effect of deleting one whole AV1 temporal unit."""
import multiprocessing as mp, tempfile,sys,subprocess,os,json,csv,hashlib
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor,as_completed
from statistics import mean
from collections import defaultdict
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from D.bench.paired_score import job
from totals import savecsv,collect,group_rows,jread,E,SCENES,np
from score import SIZE,decode,metrics
import score
out=ROOT/'C/results'
GROUPS={'boardD-key1':'All key','boardD-key6':'Every 6','boardD-key15':'Every 15','boardD':'Every 30','boardD-repair':'Requested at 11'}
def damaged(d,tempdir):
    packets=(d/'stream.obu').read_bytes()
    rows=list(csv.DictReader((d/'stream.csv').open()))
    sizes=[int(x['bytes']) for x in rows]
    assert len(sizes)==30 and sum(sizes)==len(packets)
    a=9
    pos=sum(sizes[:a])
    missing=Path(tempdir)/'missing.obu'
    missing.write_bytes(packets[:pos]+packets[pos+sizes[a]:])
    dec=decode(missing,854,480)
    assert len(dec)==29*SIZE
    return dec[:a*SIZE]+dec[(a-1)*SIZE:a*SIZE]+dec[a*SIZE:]
def one(d):
    print(job(d),flush=True)
    if d.parent.parent.name=='boardD-cut':return
    m=jread(d/'encode.json')
    with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
        frames=damaged(d,tmp)
        with Path(m['source']).open('rb') as f:src=f.read(SIZE*30)
        assert hashlib.sha256(src).hexdigest()==jread(d/'score.json')['src_sha256']
        score.ROOT=Path(tmp)
        (score.ROOT/'work').mkdir()
        v,s=metrics(src,np.frombuffer(frames,np.uint8).reshape(-1,SIZE),range(30))
        (d/'loss.json').write_text(json.dumps(dict(frame=9,held=8,vmaf=v,ssim=s,decoded_sha256=hashlib.sha256(frames).hexdigest())))
def main():
    files=[E/g/'D-480p30'/i for g in GROUPS for i in list(SCENES)[:-1]]
    cut=E/'boardD-cut/D-480p30/01'
    files.append(cut)
    assert len(files)==81
    with ProcessPoolExecutor(4,mp_context=mp.get_context('spawn')) as pool:
        for f in as_completed([pool.submit(one,d) for d in files]):f.result()
    baseline=E/'boardD-extended/D-480p30/01'
    assert jread(cut/'encode.json')['native_sha256']==jread(baseline/'encode.json')['native_sha256']
    splice=[]
    for folder in [baseline,cut]:
        x=jread(folder/'score.json');t=jread(folder/'scores.json')
        splice.append(dict(group=folder.parent.parent.name,keys=jread(folder/'encode.json')['keys'],kbps=x['kbps'],
           held_vmaf=x['held_vmaf'],cut_vmaf=mean(t['held_vmaf'][45:60]),cut_ssim=mean(t['held_ssim'][45:60]),
           d50_vmaf=x['d50_vmaf'],late=x['d50_late'],wire=x['delay_p95'],worst=x['peak_kbps']))
    savecsv(out/'splice.csv',splice)
    (out/'splice.json').write_text(json.dumps(splice,indent=1))
    result=[];clips=[]
    for group,name in GROUPS.items():
        batch=[r for r in collect(group) if r['scene']!='cam' and r['height']==480]
        v=group_rows(batch)[0]
        key=[];inter=[];loss=[]
        for r in batch:
            d=E/group/'D-480p30'/r['scene']
            lk=jread(d/'loss.json')
            assert r['native_sha256']==jread(E/'boardD'/'D-480p30'/r['scene']/'encode.json')['native_sha256']
            assert jread(d/'encode.json')['image']==jread(next(E.glob('session-pairedD-*/trial-receipt.json')))['sha256']
            timing=list(csv.DictReader((d/'stream.csv').open()))
            for row in timing:(key if int(row['key']) else inter).append(int(row['bytes']))
            loss.append(lk)
            clips.append(dict(profile=name,scene=r['scene'],video=r['video'],kbps=r['kbps'],held_vmaf=r['held_vmaf'],d50_vmaf=r['d50_vmaf'],
              loss_vmaf=mean(lk['vmaf']),loss_ssim=mean(lk['ssim']),after_loss_vmaf=mean(lk['vmaf'][9:]),keys=jread(d/'encode.json')['keys']))
        v.update(label=name,keys=len(key),key_avg=mean(key),inter_avg=mean(inter) if inter else None,
                 key_share=100*sum(key)/(sum(key)+sum(inter)),loss_vmaf=mean(mean(r['vmaf']) for r in loss),loss_ssim=mean(mean(r['ssim']) for r in loss))
        result.append(v)
        print(*(round(v[k],4) if type(v[k])==float else v[k] for k in ['label','kbps','held_vmaf','held_ssim','d50_vmaf','loss_vmaf','d50_late','keys','key_share']))
    (out/'keyframes.json').write_text(json.dumps(result,indent=1))
    savecsv(out/'keyframes.csv',result);savecsv(out/'key-clips.csv',clips)
    with (out/'key-protocol.json').open('w') as f:
        subprocess.run([sys.executable,'-B',ROOT/'review/protocol.py',*GROUPS,'boardD-cut','boardD-extended'],check=True,stdout=f)
    print(splice)
if __name__=='__main__':main()
