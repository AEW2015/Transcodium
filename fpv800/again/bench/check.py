"""Audit both the physical SRAM receipts and the compact numerical records."""
from results import *
from duel.common import SAVED
from collections import defaultdict
import re
def check_group(prefix):
    # The initial price trials used the established sender and stock driver.
    price=prefix in ('priceF','priceH')
    root=ROOT/'next' if price else N
    if price:
        path=root/'link'/(prefix+'.json')
        pinned=digest(path)
        cfg=read(path)
        assert cfg['prefix']==prefix and cfg['lock']==verify_lock(cfg['a'])
        for name,h in cfg['pinned'].items():assert digest(ROOT/name)==h,name
        cfg.update(short=False,input_bytes=3133440,srcversion='47704A471F952A5A2167B2B')
        assert cfg['srcversion'] in (root/'link/run.py').read_text()
    else:
        cfg=config(prefix)
        pinned=checked(cfg)
    req=list(trials(cfg))
    path=ROOT/cfg['route']
    signed=read(path/'audit.json')
    assert not signed['issues']
    if cfg['short']:
        assert signed['again']['input_bytes']==cfg['input_bytes']==1150976
        wrapper={'map_credit':'credit','map_ready':'ready'}.get(Path(cfg['mapping']).name,'short')
        script=BASE/('session'+cfg['a']+wrapper+'.sh')
        assert digest(BASE/'flight.py') in script.read_text() and digest(script)==cfg['pinned'][str(script.relative_to(ROOT))]
        assert digest(N/'sol/vector/filter-avx2.so') in (BASE/'flight.py').read_text()
    frames=keys=observed=retired=0
    session=None
    for lab,i,n,live in req:
        dest=root/'records'/folder(cfg,lab,i)
        assert not live and not (TMP/folder(cfg,lab,i)).exists()
        if price:
            m,r,t,v=(read(dest/(x+'.json')) for x in ('encode','score','scores','audit'))
            rows=list(csv.DictReader((dest/'stream.csv').open()))
            assert [int(row['bytes']) for row in rows]==t['bytes']
            assert m['keys']==v['keys'] and v['obu_sha256']==m['obu_sha256']==r['stream_sha256']
            assert m['active_runner']==cfg['pinned']['next/link/run.py']
            assert not (Path('/tmp/fpv800-pressure-1222')/folder(cfg,lab,i)).exists()
        else:
            m,r,t,v,rows,_=load_item(dest)
            assert m['transport_bytes']==cfg['input_bytes']
        assert m['round_lock']==pinned and m['entry']==lab and i==m['scene']
        assert m['timeline']==len(rows)==len(t['bytes'])==n
        assert m['image']==cfg['image']
        assert r['encode_skips']==r['decoder_drops']==0
        assert v['keys'][0]==0 and max(y-x for x,y in zip(v['keys'],v['keys'][1:]+[n]))<=90
        assert m['session']==(session or m['session'])
        session=m['session']
        assert all(digest(dest/f)==h for f,h in read(dest/'verified.json').items())
        assert (dest/'receiver.json').exists()==(not price and (cfg['complete'] or (i in ('01','02') and lab=='g001c5q15')))
        frames+=n;keys+=len(v['keys'])
        observed+=sum(t['bytes']);retired+=int(not (dest/'stream.obu').exists())
    folder0=root/'logs'/session
    dump=read(folder0/'audit.json')
    assert not dump['issues'] and digest(path/'routed.bit')==cfg['image']
    assert read(folder0/'preflight.json')['config']==pinned
    assert (path/'routed.twr').read_text().count('Timing Errors: 0 endpoints')==3
    assert 'drc returned with no errors or warnings' in (path/'drc.log').read_text()
    for tag,expected in [('trial',cfg['image']),('rollback',SAVED)]:
        data=read(folder0/(tag+'-receipt.json'))
        assert data['exit']==0 and data['sha256']==digest(data['image'])==expected
        assert data['part']=='LFCPNX-100' and data['load_verified'] and not data['flash_programmed']
        if tag=='trial':start=data['start']
    post=ROOT/'evidence'/('restore-'+prefix+'.log')
    assert all(x in post.read_text() for x in ('lpc7.ko: OK','8.0 GT/s PCIe\n4\n','JTAG_MATCH 1-1',SAVED))
    assert 'DONE=True BUSY=False FAIL=False' in post.read_text() and '47704A471F952A5A2167B2B' in post.read_text()
    return dict(experiment=prefix,arch=cfg['a'],start=start,restored=data['end'],configuration=pinned,route=cfg['route'],
        image=cfg['image'],input_bytes=cfg['input_bytes'],driver=cfg['srcversion'],streams=len(req),frames=frames,keys=keys,
        total_av1_bytes=observed,removed_streams=retired,trial=digest(folder0/'trial-receipt.json'),
        rollback=digest(folder0/'rollback-receipt.json'),postcheck=digest(post),session=session)
def validate():
    full=read(OUT/'final_summary.json')
    assert len(full)==8
    for q in full:
        assert max(q['peak_payload_second'],q['peak_completed_second'],q['max_rolling_bytes'])<=100000
        assert q['fail_30']==q['window_fail']==q['encode_skips']==q['decoder_drops']==0
        assert abs(q['receipt_fps']-30)<.02
        if 'suite' in q['scope']:assert (q['packets'],q['keys'],q['inter'],q['cuts'])==(14850,184,14666,31)
    reference={};post={};by_arch=defaultdict(dict)
    for stem in ('base','transit','final'):
        for ev in read(OUT/(stem+'_sessions.json')):
            idx=ev['scene']
            if idx=='cam':continue
            assert idx in PICS and ev['frames']==int(PICS[idx]['frames'])
            dest=N/ev['file'];a=ev['arch']
            ref=read(dest/'audit.json')
            key=(ev['source_sha256'],ev['input_sha256'],ref['keys'],ref['cuts'])
            assert reference.setdefault(idx,key)==key
            if stem!='base':assert post.setdefault(idx,ev['filtered_sha256'])==ev['filtered_sha256']
            if stem=='final':by_arch[a][idx]=ev
    assert len(post)==len(reference)==16 and len(by_arch)==2
    same=[]
    for i in PICS:
        f,h=by_arch['F'][i],by_arch['H'][i]
        assert f['frames']==h['frames'] and f['keys']==h['keys']
        rows=[list(csv.DictReader((N/ep['file']/'stream.csv').open()))for ep in (f,h)]
        prev=True;inter_new=0;keys_changed=0;length=0
        for a,b in zip(*rows,strict=True):
            assert (a['key'],a['frame_id'])==(b['key'],b['frame_id'])
            eq=a['last_check128']==b['last_check128']
            if a['key']=='1':keys_changed+=int(not eq)
            elif prev:inter_new+=int(not eq)
            length+=int(a['bytes']!=b['bytes'])
            prev=eq
        same.append(dict(scene=i,source=PICS[i]['name'],pictures=f['frames'],keys=f['keys'],
            same_OBU=f['bitstream_sha256']==h['bitstream_sha256'],same_decode=f['decoder_sha256']==h['decoder_sha256'],
            different_keys=keys_changed,inter_mismatch_after_equal_last=inter_new,different_lengths=length))
    report.write('matched',same)
if __name__=='__main__':
    assert __debug__
    names=sys.argv[1:] or ['priceF','priceH','filterF','filterH','vectorF','vectorH','shortH','transitH','focusF','focusH']
    evidence=[check_group(p) for p in names]
    print('PASS',len(evidence),'loads',sum(r['frames'] for r in evidence),'frames')
    if not sys.argv[1:]:
        assert sum(r['frames'] for r in evidence)==80550
        assert all(r['streams']==r['removed_streams'] for r in evidence)
        report.write('receipts',evidence)
        validate()
        assert not any(p.is_file() for p in TMP.rglob('*'))
        print('PASS full pair and media retirement')
