"""Pool fixed-reconstruction screens, and separately summarize actual coded trials."""
from collections import Counter,defaultdict
import csv,json
from pathlib import Path
ROOT=Path(__file__).resolve().parent/'results'
def save(name,rows):
    if not rows:return
    with (ROOT/name).open('w') as f:
        wr=csv.DictWriter(f,fieldnames=rows[0]);wr.writeheader();wr.writerows(rows)
def load(path):
    with path.open() as f:return list(csv.DictReader(f))
def aggregate():
    trials=[];samples=defaultdict(Counter)
    for path in sorted(ROOT.glob('*/results.json')):
        trial=json.loads(path.read_text())
        if trial['frames']!=30:continue
        idx=trial['scene']
        rows=load(path.parent/'stream.csv')
        trials.append({k:trial[k] for k in 'mode cost scene frames d50_vmaf d50_neg d50_ssim late delay_p95 service_p95 bps peak_frame_bytes max_rolling_bytes axi_MBps'.split()} |
                      dict(gain=trial.get('gain',5),aq=trial.get('aq',0),preset=trial.get('cdef_preset',0),key_count=sum(int(r['key']) for r in rows),moving=sum(int(r['moved']) for r in rows),far=sum(int(r.get('far',0)) for r in rows),fine=sum(int(r.get('fine',r.get('strips',0))) for r in rows),
                           psnr_y=trial.get('psnr_y'),psnr_cb=trial.get('psnr_cb'),psnr_cr=trial.get('psnr_cr')))
        if trial['mode']!='base':continue
        for r in load(path.parent/'predict.csv'):
            opt=r.pop('option');mode=r.pop('mode');r.pop('frame')
            values={k:int(v) for k,v in r.items()}
            for group in ([idx,'flight','suite'] if int(idx)<=2 else [idx,'suite']):
                samples[group,mode,opt].update(values)
    summary=[]
    for (group,mode,opt),s in samples.items():
        b=samples[group,mode,'nine'];n=s['blocks'];pix=s['pixels'];frames=n/1620
        data=dict(group=group,mode=mode,option=opt,inter_frames=int(frames),offers=s['offered']/n,tests=s['tested']/n,
             best_mae=s['best_sad']/pix,selected_mae=s['selected_sad']/pix,native_mae=s['native_sad']/pix,priced_mae=s['priced']/pix,
             active=s['moved']/n,old=s['older']/n,far=s['wide']/n,fine=s['fine']/n,estimated_bpf=s['bits']/frames,
             delta_estimated_bpf=(s['bits']-b['bits'])/frames,hard_fraction=s['last_failed']/n,
             hard_choose_old=s['older_failed']/max(s['last_failed'],1))
        for k in ['best_sad','selected_sad','native_sad','priced']:data['reduction_pct_'+k]=100*(1-s[k]/b[k]) if b[k] else 0
        summary.append(data)
        if group=='flight' and mode=='price64':
            print(f"{opt:14s} {data['reduction_pct_best_sad']:6.2f} {data['reduction_pct_selected_sad']:6.2f} {data['reduction_pct_native_sad']:6.2f} {data['reduction_pct_priced']:6.2f} {data['delta_estimated_bpf']:5.0f} {data['hard_choose_old']:5.1%}")
    save('prediction.csv',summary);save('coded.csv',trials)
if __name__=='__main__':aggregate()
