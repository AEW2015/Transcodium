"""Recheck the immutable sources, volatile programming records and all observed frame traces."""
from results import *
from pilot.astra.settings import PARAMS, TRACK
from collections import Counter
def check(prefix):
    cfg=config(prefix)
    c=checked(cfg)
    route=ROOT/cfg['route']
    assert digest(route/'routed.bit')==cfg['image'] and cfg['input_bytes']==1150976
    assert not read(route/'audit.json')['issues']
    physical=read(route/'audit.json')['route']
    assert Path(physical['path']).resolve()==route.resolve()
    for name in ('routed.bit','routed.udb','routed.twr','par.log','drc.log'):
        assert physical['hashes'][name]==digest(route/name)
    assert (route/'routed.twr').read_text().count('Timing Errors: 0 endpoints')==3
    assert 'drc returned with no errors or warnings' in (route/'drc.log').read_text()
    assert 'PAR_SUMMARY::Number of unrouted conns = 0' in (route/'par.log').read_text()
    arch=cfg['a']
    count=Counter()
    session=None
    paths={}
    for lab,i,n,live in trials(cfg):
        rel=folder(cfg,lab,i)
        dest=N/'records'/rel
        m,r,t,v,rows,_=load_item(dest)
        assert not (TMP/rel).exists(),str(rel)
        assert m['entry']==lab and m['scene']==i and m['session']==(session or m['session'])
        assert m['round_lock']==c and m['transport_bytes']==cfg['input_bytes'] and m['image']==cfg['image']
        assert m['timeline']==n and m['live']==live
        if not live:
            assert n==len(rows)==r['decoded']==r['coded'] and not r['decoder_drops'] and not r['encode_skips']
            bits=0
            assert m['period']==period(lab) and v['keys'][0]==0 and max(y-x for x,y in zip(v['keys'],v['keys'][1:]+[n]))<=period(lab)
            for j,x in enumerate(rows):
                assert int(x['scheduled_ns'])==int(rows[0]['scheduled_ns'])+j*10**9//30
                assert int(x['frame'])==j and int(x['key'])==(j in v['keys'])
                bits+=int(x['bytes'])
            stamp=(v['raw'],v['submitted'],v['keys'],v['cuts'])
            assert paths.setdefault(('src',i),v['raw'])==v['raw']
            assert paths.setdefault(('variant',i,variant(lab)),v['submitted'])==v['submitted']
            assert paths.setdefault(('cadence',i,period(lab)),(v['keys'],v['cuts']))==(v['keys'],v['cuts'])
            assert max(sum(t['bytes'][j:j+30]) for j in range(n-29))<=100000
            q=extra([(m,r,t,v,rows,_)],'full')
            assert max(q['peak_payload_second'],q['peak_completed_second'])<=98000
            if cfg['complete']:
                baseline=read(ROOT/'improve/results/final_sessions.json')
                ref,=[p for p in baseline if p['arch']==arch and p['scene']==i]
                before=read(ROOT/'improve'/ref['file']/'audit.json')
                assert v['raw']==ref['input_sha256'] and v['cuts']==before['cuts']
                if variant(lab)=='a':assert v['submitted']==ref['filtered_sha256']
                if period(lab)==90:assert v['keys']==before['keys']
                assert r['src_sha256']==ref['source_sha256']
        session=m['session']
        if cfg['complete']:
            rx=read(dest/'receiver.json')
            assert rx['obu_sha256']==m['obu_sha256']
            assert rx['params']==list(PARAMS) and rx['track_params']==list(TRACK)
            fixed=N/'astra/frozen.json'
            assert digest(fixed)=='9758a64d4ac816d438db8144c34f531049af5dc3ee911f566388bf67164c41ea'
            assert all(rx[k]==v for k,v in read(fixed).items())
            assert all(digest(ROOT/k)==h for k,h in rx['identities'].items())
            assert all(len(t['selected'])==len(ns)for ns in rx['elapsed_ns'].values())
            for focus in (['full'] if live else ['full','holdout']):
                rows=rx[focus]
                assert all(rows['split_tasks'][k]==rows['track' if k.startswith('track') else 'filter']['tasks'][k] for k in rows['split_tasks'])
        count['frames']+=n
        count['streams']+=1
        count['keys']+=len(v['keys'])
        count['bytes']+=sum(t['bytes'])
        count['removed']+=int(not (dest/'stream.obu').exists())
    assert count['removed']==count['streams']
    d=N/'logs'/session
    assert read(d/'preflight.json')['config']==c
    assert not read(d/'audit.json')['issues']
    for trial,image in [('trial',cfg['image']),('rollback',SAVED)]:
        receipt=read(d/(trial+'-receipt.json'))
        assert receipt['load_verified'] and not receipt['flash_programmed'] and receipt['exit']==0
        assert receipt['sha256']==image==digest(receipt['image']) and receipt['part']=='LFCPNX-100'
        assert receipt['port']=='1-1' and receipt['idcode']=='0x10f4043'
        if trial=='trial':start=receipt['start']
    post=ROOT/'evidence'/('restore-'+prefix+'.log')
    assert all(w in post.read_text() for w in (SAVED,'DONE=True BUSY=False FAIL=False','lpc7.ko: OK','8.0 GT/s PCIe\n4\n','47704A471F952A5A2167B2B','JTAG_MATCH 1-1'))
    return dict(experiment=prefix,arch=arch,route=cfg['route'],session=session,start=start,restored=receipt['end'],
        frames=count['frames'],keys=count['keys'],streams=count['streams'],removed_streams=count['removed'],
        av1_bytes=count['bytes'],image=cfg['image'],config=c,trial=digest(d/'trial-receipt.json'),
        rollback=digest(d/'rollback-receipt.json'),postcheck=digest(post),driver=cfg['srcversion'])
def match(stem):
    records=read(OUT/(stem+'_sessions.json'))
    hardware=read(OUT/(stem+'_hardware.json'))
    assert len({r['bitstream'] for r in hardware})==2
    assert all(('radio' if stem=='final' else 'stretch') in r['route'] for r in hardware)
    per={a:{x['scene']:x for x in records if x['arch']==a and x['scene']!='cam'}for a in 'FH'}
    assert all(list(p)==list(PICS)for p in per.values())
    out=[]
    for i in PICS:
        f,h=per['F'][i],per['H'][i]
        for k in ('source_sha256','input_sha256','filtered_sha256','keys','frames','cuts'):assert f[k]==h[k]
        rows=[list(csv.DictReader((N/r['file']/'stream.csv').open())) for r in (f,h)]
        mismatch=different=inter=changed=0;prev=True
        for x,y in zip(*rows,strict=True):
            fx,fy=int(x['frame_id']),int(y['frame_id'])
            assert x['key']==y['key'] and (fx^(fy))&~(15<<40)==0
            changed+=int(fx!=fy)
            equal=x['last_check128']==y['last_check128']
            if x['key']=='1':mismatch+=int(not equal)
            elif prev:inter+=int(not equal)
            different+=int(x['bytes']!=y['bytes'])
            prev=equal
        out.append(dict(scene=i,name=PICS[i]['name'],keys=f['keys'],pictures=f['frames'],same_OBU=f['bitstream_sha256']==h['bitstream_sha256'],different_aq=changed,different_keys=mismatch,inter_mismatch_after_equal_last=inter,different_lengths=different))
    report.write(stem+'_matched',out)
    print(stem,'independent matches checked',sum(r['different_keys']for r in out),'differing keys',sum(r['inter_mismatch_after_equal_last']for r in out),'new inter differences')
if __name__=='__main__':
    assert __debug__
    receipts=[check(p) for p in sys.argv[1:]]
    if not receipts:
        prefixes=sorted({read(p)['experiment']for p in (N/'records').glob('*/*/*/encode.json')})
        receipts=sorted([check(p)for p in prefixes],key=lambda r:r['start'])
        assert not any(p.is_file() for p in TMP.rglob('*'))
        report.write('receipts',receipts)
        match('final')
        if (OUT/'control_sessions.json').exists():match('control')
    print('PASS',len(receipts),'SRAM sessions',sum(r['frames']for r in receipts),'frames')
