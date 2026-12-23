"""Co-locate decoded skip and motion masks at matched times and positions."""
from collections import Counter
from mi import HERE, EVIDENCE, require, json, np, csv, digest
from extract import LAST, SKIP

RESULTS=HERE/'results'


def rows(batch):
    parent=RESULTS/batch
    with (parent/'scenes.csv').open() as records:
        for row in csv.DictReader(records):
            arch,h,scene=row['arch'],row['height'],row['scene']
            p=EVIDENCE/row['group']/f'{arch}-{h}p30'/scene
            meta=json.loads((p/'encode.json').read_text())
            require(h=='480' and meta['obu_sha256']==row['obu_sha256'],'wrong capture')
            with np.load(parent/row['raster'],allow_pickle=False) as saved:
                grid=saved['codes']
            require(digest(grid)==row['raster_sha256'],'map digest mismatch')
            yield meta,grid[:,:30,:54]


def compare(before,after):
    results=[]
    for (m,x),(n,y) in zip(rows(before),rows(after),strict=True):
        require(all(m[k]==n[k] for k in ('scene','width','height','fps','source','start',
                     'timeline','source_frames','keys','native_sha256')),'input or cadence differs')
        require(m['arch']=='E' and n['arch']=='F' and not (x&15).any(),'unexpected pair')
        require(np.array_equal(x&LAST,y&LAST),'different temporal references')
        common=(y&LAST)!=0
        moved=(y&15)!=0
        sx,sy=(x&SKIP)!=0,(y&SKIP)!=0
        counts=Counter()
        for label,mask in [('visible',common),('moving',moved),('stationary',common&~moved)]:
            counts[label]=int(mask.sum())
            counts[label+'_skip_before']=int((mask&sx).sum())
            counts[label+'_skip_after']=int((mask&sy).sum())
            counts[label+'_skip_both']=int((mask&sx&sy).sum())
        results.append((m['scene'],counts))
    require([x for x,t in results]==[f'{i:02d}' for i in range(1,17)],'missing clips')
    for subset,selected in [('suite',results),('pov',results[:4])]:
        totals=Counter()
        for _,values in selected:totals.update(values)
        percentages={}
        for k in ['visible','moving','stationary']:
            for period in ['before','after']:
                field=k+'_skip_'+period
                percentages[field+'_pct']=round(100*totals[field]/totals[k],6)
        yield dict(before=before,after=after,subset=subset,**percentages,**totals)


if __name__=='__main__':
    output=[line for groups in [('e30','f30'),('e30','f9'),('e90','f90')] for line in compare(*groups)]
    with (RESULTS/'paired.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=output[0])
        writer.writeheader()
        writer.writerows(output)
    for row in output:
        print(row['before'],row['after'],row['subset'],row['moving'],
              row['moving_skip_before_pct'],row['moving_skip_after_pct'])
