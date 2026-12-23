"""Re-evaluate stale deadline records and validate that a future frame is never presented."""
from score import *
def stale(p):
    t=json.loads(p.read_text())
    return any(j>k for col in ('d33_source','d50_source','d67_source') for k,j in enumerate(t[col]))
def refresh(p):
    folder=p.parent
    data=json.loads(p.read_text())
    meta=json.loads((folder/'encode.json').read_text())
    row=json.loads((folder/'score.json').read_text())
    for name in ('d33','d50','d67'):
        what=name+'_source'
        if not any(j>k for k,j in enumerate(data[what])): continue
        shown=[min(a,b) for a,b in zip(data['held_source'],data[what])]
        data[what]=shown
        row[name+'_blank']=shown.count(-1)
        row[name+'_unused']=row['coded']-len(set(shown)-{-1})
        row[name+'_fresh']=sum(k==j for k,j in enumerate(shown))
        row[name+'_repeats']=sum(a==b and a>=0 for a,b in zip(shown,shown[1:]))
        if name=='d50':
            if shown==data['held_source']:
                for key in ('vmaf','ssim'):
                    data['d50_'+key]=data['held_'+key]
                    row['d50_'+key]=row['held_'+key]
            else:
                src=Path(meta['source'])
                with src.open('rb') as f:
                    f.seek(SIZE*meta['start']); ref=f.read(SIZE*meta['timeline'])
                pics=np.frombuffer(decode(folder/'stream.obu',meta['width'],meta['height']),np.uint8).reshape(-1,SIZE)
                v,s=metrics(ref,pics,[data['selected'].index(j) if j>=0 else -1 for j in shown])
                data['d50_vmaf'],data['d50_ssim']=v,s
                row['d50_vmaf'],row['d50_ssim']=mean(v),mean(s)
    (folder/'score.json').write_text(json.dumps(row,indent=1))
    p.write_text(json.dumps(data,indent=1))
    assert not stale(p)
if __name__=='__main__':
    for x in sys.argv[1:]:
        for p in sorted((E/x).glob('*/*/scores.json')):
            if p.with_name('score.json').is_file() and stale(p):
                print(p,flush=True);refresh(p)
