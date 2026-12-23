"""Verify saved mode maps and pool inter-block fractions by capture group."""
from collections import Counter, defaultdict
from extract import metrics
from mi import HERE, csv, json, np, digest, filehash, require, sys

FILMS=['e30','f30','f9','j30','e90','f90','j90']
ALL=['baseline','finalists','live30',*FILMS]


def collect(name):
    root=HERE/'results'/name
    require(root.resolve().parent==HERE/'results','invalid result group')
    proof=json.loads((root/'manifest.json').read_text())
    require(proof['status']=='PASS','incomplete extraction')
    for path,sha in proof['scripts'].items():
        require(filehash(HERE/path)==sha,'changed extraction source')
    for table,sha in proof['csv_sha256'].items():
        require(filehash(root/table)==sha,'table digest mismatch')
    with (root/'scenes.csv').open() as data:
        scenes=list(csv.DictReader(data))
    with (root/'frames.csv').open() as data:
        frames=iter(list(csv.DictReader(data)))
    require(proof['scenes']==len(scenes),'missing scene')
    if name in FILMS:
        require([x['scene'] for x in scenes]==[f'{i:02d}' for i in range(1,17)]
                and sum(int(x['frames']) for x in scenes)==14850,'incomplete film sweep')
    aggregate=defaultdict(Counter)
    for row in scenes:
        w,h=int(row['width']),int(row['height'])
        f=root/row['raster']
        require(f.resolve().parent==root,'bad raster path')
        with np.load(f,allow_pickle=False) as stored:
            grid=stored['codes']
        require(grid.dtype==np.uint8 and digest(grid)==row['raster_sha256'],'map digest mismatch')
        require(grid.shape==(int(row['frames']),4*((h+63)//64),4*((w+63)//64)),'wrong map geometry')
        summed=Counter()
        for i,plane in enumerate(grid):
            trace=next(frames)
            require(int(trace['frame'])==i and all(trace[k]==row[k] for k in
                    ['group','scene','width','height','arch']),'frame order')
            actual=metrics(plane,w,h)
            require(all(int(trace[k])==v for k,v in actual.items()),'frame histogram mismatch')
            summed.update(actual)
            summed.update(keys=int(trace['key']),frames=1)
        require(all(int(row[k])==v for k,v in summed.items()),'scene histogram mismatch')
        kind=('live' if 'live' in row['group'] else 'camera replay') if row['scene']=='cam' else 'benchmarks'
        group=aggregate[(name,row['group'],kind,h,int(row['gain_code']))]
        group.update(summed)
        group['scenes']+=1
        fields=('nonzero_mv','skip')
        for k in fields:
            group['sum_scene_'+k]+=summed['visible_'+k+'_blocks']/summed['visible_last_blocks']
        if row['scene'] in ('01','02','03','04'):
            group['pov_visible_last']+=summed['visible_last_blocks']
            group['pov_visible_nonzero_mv']+=summed['visible_nonzero_mv_blocks']
            group['pov_visible_skip']+=summed['visible_skip_blocks']
    require(next(frames,None) is None,'extra frames')
    for k,v in proof['counts'].items():
        require(v==sum(row[k] for row in aggregate.values()),'wrong sum '+k)
    for (batch,g,kind,h,code),row in aggregate.items():
        def rate(num,den):
            return round(100*row[num]/row[den],6) if row[den] else ''
        eq_mv=round(100*row.pop('sum_scene_nonzero_mv')/row['scenes'],6)
        eq_skip=round(100*row.pop('sum_scene_skip')/row['scenes'],6)
        yield dict(batch=batch,group=g,source=kind,height=h,gain_code=code,
                   visible_mv_pct=rate('visible_nonzero_mv_blocks','visible_last_blocks'),
                   visible_skip_pct=rate('visible_skip_blocks','visible_last_blocks'),
                   pov_visible_mv_pct=rate('pov_visible_nonzero_mv','pov_visible_last'),
                   pov_visible_skip_pct=rate('pov_visible_skip','pov_visible_last'),
                   scene_mean_visible_mv_pct=eq_mv,scene_mean_visible_skip_pct=eq_skip,
                   skip_given_nonzero_mv_pct=rate('nonzero_mv_skip_blocks','nonzero_mv_blocks'),
                   coded_mv_pct=rate('nonzero_mv_blocks','last_blocks'),
                   coded_skip_pct=rate('skip_blocks','last_blocks'),**row)


if __name__=='__main__':
    groups=sys.argv[1:] or ALL
    data=[row for name in groups for row in collect(name)]
    columns=list(dict.fromkeys(k for row in data for k in row))
    with (HERE/'results/summary.csv').open('w',newline='') as out:
        writer=csv.DictWriter(out,fieldnames=columns)
        writer.writeheader()
        writer.writerows(data)
    for row in data:
        print(row['group'],row['source'],row['height'],row['frames'],row['keys'],
              row['visible_mv_pct'],row['visible_skip_pct'],row['pov_visible_mv_pct'])
