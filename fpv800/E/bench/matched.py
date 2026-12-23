"""Paired comparisons keyed by identical source window, native bytes and presentation rate."""
from pathlib import Path
import sys,statistics as st,json
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from E.bench.measurements import OUT,table,jread,np,E
data=jread(OUT/'scenes.json')
inputs={(v['group'],v['height'],v['scene']):v for v in data if v['scene']!='cam'}
profiles={(q['group'],q['height']) for q in jread(OUT/'profiles.json')}
rng=np.random.default_rng(800)
boot=rng.integers(0,16,(20000,16))
scenes=[];pairs=[]
def paired(g1,g2,h,experiment,h2=None):
    h2=h if h2 is None else h2
    if (g1,h) not in profiles or (g2,h2) not in profiles:return
    trial=dict(before=g1,after=g2,height=h,after_height=h2,effect=experiment)
    rows=[]
    for k in range(1,17):
        i=f'{k:02d}'
        a,b=inputs[g1,h,i],inputs[g2,h2,i]
        for field in ('first','fps','frames','coded','src_sha256','d50_track_ref','d50_word_ref','d50_object_ref'):
            assert a[field]==b[field],(g1,g2,h,i,field)
        assert (a['native_sha256']==b['native_sha256'])==(h==h2)
        row=dict(**trial,scene=i,video=a['video'],native_sha256=a['native_sha256'],
                 after_native_sha256=b['native_sha256'],
                 identical_packet_stream=a['stream_sha256']==b['stream_sha256'],
                 identical_presentation=a['deco_sha256']==b['deco_sha256'])
        kv=['kbps','service_ms','p95_ms','delay_p95','held_vmaf','held_ssim','d50_vmaf','d50_ssim',
            'd50_late','d50_track_match','d50_object_match','d50_word_match']
        for key in kv:row['change_'+key]=b[key]-a[key]
        rows.append(row)
    scenes.extend(rows)
    summary=dict(**trial,scenes=len(rows),same_obus=sum(q['identical_packet_stream'] for q in rows),
                 same_presentation=sum(q['identical_presentation'] for q in rows))
    for key in kv:
        raw=np.array([q['change_'+key] for q in rows],dtype='f8')
        if key.endswith('_match') or key=='d50_late':summary[key]=float(raw.sum());continue
        summary[key]=float(raw.mean())
        if key.startswith('d50_'):
            low,high=np.percentile(raw[boot].mean(axis=1),[2.5,97.5])
            summary.update({key+'_low':float(low),key+'_high':float(high),key+'_pov':float(raw[:4].mean()),key+'_wins':int((raw>0).sum())})
    pairs.append(summary)
for h in (360,480,540):
    for label,variants in [('Double key interval',('boardE-extended','boardE-gop60')),
        ('Triple key interval',('boardE-extended','boardE-gop90')),
        ('Adaptive refresh',('boardE-full','boardE-refresh-full')),
        ('Repeat adaptive refresh',('boardE-full','boardE-retest-full')),
        ('Effect of loaded host',('boardE-retest-full','boardE-refresh-full')),
        ('Adaptive refresh, wide',('boardJ-full','boardJ-refresh-full')),
        ('Repeat adaptive refresh',('boardJ-full','boardJ-retest-full')),
        ('Effect of loaded host',('boardJ-retest-full','boardJ-refresh-full')),
        ('Adaptive refresh, motion',('boardF-tuned-full','boardF-refresh-full')),
        ('Motion threshold',('boardF-full','boardF-tuned-full')),
        ('Tuned search',('boardE-full','boardF-tuned-full')),
        ('Tuned search with refresh',('boardE-refresh-full','boardF-refresh-full')),
        ('Search on repeat',('boardE-retest-full','boardF-refresh-full')),
        ('Internal skip',('boardD','boardE')),('Extended skip',('boardD-extended','boardE-extended')),
        ('Internal search',('boardE','boardF')),('Extended search',('boardE-extended','boardF-extended')),
        ('Full update',('boardC-full','boardE-full')),('Full search',('boardE-full','boardF-full')),
        ('Internal search model',('rtlE','rtlF')),('LPDDR4 search model',('rtlG-shared','rtlH-shared')),
        ('Memory model',('rtlE','rtlG-shared')),('Memory model, search',('rtlF','rtlH-shared')),
        ('Memory model, tuned search',('rtlF-mv9','rtlH-shared-mv9')),
        ('Memory model, wide versus internal',('rtlE','rtlK-shared')),
        ('Memory model, wide',('rtlJ-shared','rtlK-shared')),('Wide control',('rtlG-shared','rtlK-shared')),
        ('Memory only',('boardE','boardG')),('Memory only',('boardE','boardK')),('Memory only',('boardJ','boardK')),
        ('Memory, search',('boardF','boardH')),('LPDDR4 search',('boardK','boardH')),('LPDDR4 search',('boardG','boardH')),
        ('Extended memory, search',('boardF-extended','boardH-extended')),
        ('Memory, tuned search',('boardF-tuned-full','boardH-tuned-full')),
        ('Memory, tuned search with refresh',('boardF-refresh-full','boardH-refresh-full')),
        ('Memory, adaptive refresh',('boardE-retest-full','boardK-refresh-full')),
        ('Memory, wide adaptive refresh',('boardJ-retest-full','boardK-refresh-full')),
        ('LPDDR4 motion threshold',('boardH-full','boardH-tuned-full')),
        ('LPDDR4 tuned search with refresh',('boardK-refresh-full','boardH-refresh-full')),
        ('LPDDR4 adaptive refresh, motion',('boardH-tuned-full','boardH-refresh-full')),
        ('LPDDR4 adaptive refresh',('boardK-full','boardK-refresh-full')),
        ('Full memory',('boardE-full','boardK-full')),('Full memory, wide',('boardJ-full','boardK-full')),
        ('Full memory, search',('boardF-full','boardH-full')),('Full external search',('boardK-full','boardH-full'))]:
        paired(*variants,h,label)
for first,second in [('boardE-full','boardJ-full'),('boardE-refresh-full','boardJ-refresh-full'),
                     ('boardF-refresh-full','boardJ-retest-full'),('boardE-retest-full','boardJ-retest-full'),('boardK-full','boardK-full'),
                     ('boardK-refresh-full','boardK-refresh-full'),('boardH-refresh-full','boardK-refresh-full'),
                     ('boardK','boardK'),('boardE','boardJ'),('rtlK-shared','rtlK-shared')]:
    paired(first,second,480,'Resolution change',540)
table('paired',pairs);table('paired-scenes',scenes)
print('Validated',len(pairs),'pairs')
