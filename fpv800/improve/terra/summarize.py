"""Summarize paired arithmetic means and flag clear gains over boost 8."""
from pathlib import Path
import csv,json,sys
def read(d,i):
    return list(csv.DictReader((d/f'F{i:02d}.csv').open()))
def main(names):
    tab=[]
    for name in names:
        d=Path(name)
        for a,b in zip(read(d,1),read(d,2),strict=True):
            assert a['params']==b['params'] and a['name']==b['name'] and a['ticks']==b['ticks']=='44'
            tab.append(dict(stage=name,name=a['name'],params=a['params'],
                       **{k:(float(a[k])+float(b[k]))/2 for k in ['vmaf','neg','float_ssim','psnr_y','psnr_cb','psnr_cr']},
                       p95_ms_max=max(float(a['p95_ms']),float(b['p95_ms']))))
    ref=next(row for row in tab if row['name']=='current')
    for row in tab:
        for metric in ['vmaf','neg','float_ssim']:row['delta_'+metric]=row[metric]-ref[metric]
        row['eligible']=int(all(row['delta_'+k]>=0 for k in ['vmaf','neg','float_ssim']))
    tab.sort(key=lambda row:-row['vmaf'])
    with Path('screen.csv').open('w')as f:
        w=csv.DictWriter(f,fieldnames=tab[0]);w.writeheader();w.writerows(tab)
    for r in tab:
        if r['eligible'] or r['name']=='copy':
            print(r['name'],r['params'],*(f"{r['delta_'+k]:+.5f}"for k in ('vmaf','neg','float_ssim')))
if __name__=='__main__':main(sys.argv[1:])
