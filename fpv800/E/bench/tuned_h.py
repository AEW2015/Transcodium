"""Generate optional gain-9 H trials from the reviewed H paired runner.

Offline only. This script neither loads a board nor runs the generated session.
Run the notebook Python on H/build/cadence_test.py after generation.
"""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[2]
H=ROOT/'H'
BUILD=H/'build'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sub(source,old,new,n=1):
    if source.count(old)!=n:
        raise ValueError(f'unexpected runner near {old!r}')
    return source.replace(old,new)


def capture(source):
    # Only the trial schedule, key policy, gain and receipt selection change.
    first=source.index('def trials(full=False):')
    end=source.index('from H.bench.key_policy import KeyPolicy',first)
    out=source[:first]+'''def trials(full=False):
    yield Trial('boardH-live90','cam',480,30,960,True,True)
    if full:
        for r in SUITE:
            for kind in ('tuned','refresh'):
                yield Trial('boardH-'+kind+'-full',r['id'],480,30,int(r['frames']))

'''+source[end:]
    out=sub(out,'self.group=="boardH-full"','self.group.endswith("-full")')
    out=sub(out,"t.group=='boardH-full'","t.group.endswith('-full')",3)
    out=sub(out,"""    cadence=KeyPolicy(period=rate,auto_cut=t.group=='boardH-cut')
    gain=int(t.group.split('-mv')[1]) if '-mv' in t.group else 0
    assert not gain or mod.__name__.split('.')[0] in ('F','H')""",
        """    detect=t.group in ('boardH-refresh-full','boardH-live90')
    cadence=KeyPolicy(period=90 if detect else rate,auto_cut=detect)
    gain=0 if t.group=='mock' else 9
    assert mod.__name__=='H.lpc7h'""")
    out=sub(out,"""        if t.group=='boardH-repair':
            if j in (11,13):assert cadence.notify_loss(j-2)
            if j in (2,16):assert cadence.acknowledge(j-2)
""",'')
    out=sub(out,"""    if t.group=='boardH-repair':assert stats['keys']==[0,11,14]
    if t.group=='boardH-cut':assert stats['keys']==[0,30,45,75]""",
        """    stats.update(period=cadence.period,auto_cut=detect)
    assert stats['keys'][0]==0 and all(0<b-a<=cadence.period for a,b in zip(stats['keys'],stats['keys'][1:]+[len(frames)]))
    if not detect:assert stats['keys']==list(range(0,len(frames),30))""")
    out=sub(out,'Add all 14,850 full-length replay pictures','Add both complete 14,850-picture sweeps')
    out=sub(out,'if a.only_full:run=run[-len(SUITE):]','if a.only_full:run=run[-2*len(SUITE):]')
    out=sub(out,'if a.variants:run.extend(variants())','assert not a.variants')
    out=sub(out,'(16 if a.only_full else 86+16*a.full+128*a.variants)','(32 if a.only_full else 1+32*a.full)')
    out=sub(out,'H/results/paired-test.json','H/results/cadence-test.json')
    # In particular, preserve the process-local reader lifetime, cross-trial
    # generation, ioctl and per-frame snapshot timing without modifications.
    for start,stop in [('    with (Path.home()',None),
                       ('        key=cadence.select','    with (d/\'stream.obu\')')]:
        a=source[source.index(start):source.index(stop) if stop else None]
        if out.count(a)!=1:raise ValueError('H session or frame sequence changed')
    return out


EXTRA=r'''
# The ordinary 360/480 camera fixtures above carry gain 0. Additionally
# replay H's recorded gain-9 OBU, LAST and AXI data with reconstructed
# LPC7 envelopes and synthetic BAR words. No new device or simulator calls.
import struct
planned=list(app.trials(True))
assert len(planned)==len(set(t.target for t in planned))==33
assert list(app.trials())==planned[:1]
assert planned[0]==app.Trial('boardH-live90','cam',480,30,960,True,True)
assert sum(t.n for t in planned[1:])==29700
for i,(a,b) in enumerate(zip(planned[1::2],planned[2::2]),1):
    assert a.group=='boardH-tuned-full' and b.group=='boardH-refresh-full'
    assert a.idx==b.idx==f'{i:02}' and a.n==b.n and a.native==b.native
    assert all(t.reference is None and t.height==480 and t.rate==30 for t in (a,b))
    assert a.native.stat().st_size==854*480*3//2*a.n
    assert app.input_record(a)==app.input_record(b)
assert app.sha(C/'bench/key_policy.py')==app.sha(C.parent/'F/bench/key_policy.py')
proof=json.loads((C/'verify/results.json').read_text())
motion={}
for name in ('ingress_pair.sv','motion_axi.sv','motion_cache.sv','aligned_sad.sv'):
    motion[name]=app.sha(C/'build/map6/inputs'/name)
    assert motion[name]==proof['shared'][name]
    assert motion[name]==app.sha(C.parent/'E/ddr/matched/build/shared-H/rtl'/name)
p=app.E/'rtlH-shared-mv9/H-480p30/02'
meta=json.loads((p/'encode.json').read_text())
assert meta['arch']=='H' and meta['gain_code']==9 and meta['pictures']==30
assert meta['binary_sha256']==app.sha(C.parent/'E/ddr/matched/build/shared-H/obj/Vprobe')
assert meta['trace_sha256']==app.sha(p/'stream.csv') and meta['obu_sha256']==app.sha(p/'stream.obu')
with (p/'stream.csv').open() as trace: rtl=list(app.csv.DictReader(trace))
raw=app.path('02',480,30,30)
assert app.sha(raw)==meta['native_sha256']
native=memoryview(raw.read_bytes())
size=854*480*3//2
assert len(native)==size*len(rtl)==size*30
packet_stream=(p/'stream.obu').read_bytes()
endpoints=[0]
for r in rtl:endpoints.append(endpoints[-1]+int(r['bytes']))
assert endpoints[-1]==len(packet_stream)


def replay_ioctl(fd,cmd,request=None,mutable=None):
    assert fd==9384
    if cmd==app.lpc7.LPC7_RESET:return 0
    assert cmd==app.lpc7.LPC7_FRAME and mutable
    ip,op,fid,*tail=app.lpc7.FRAME.unpack(request)
    j=len(seen)
    seen.append(ip)
    r=rtl[j]
    key=int(r['key'])
    assert not any(tail) and fid==int(r['frame_id'])==((key<<61)|(1<<56)|(9<<48)|(2<<24)|j)
    assert ct.string_at(ip,3133440)==app.mod.pack(native[j*size:(j+1)*size],854,480)
    pkt=packet_stream[endpoints[j]:endpoints[j+1]]
    # Account for a one- or two-byte LEB in the frame OBU.
    wrap=app.mod._encoder.packet
    header=len(wrap(b'',854,480,160,key))
    tiles=[pkt[k:] for k in (header,header+1) if wrap(pkt[k:],854,480,160,key)==pkt]
    assert len(tiles)==1
    tile=tiles[0]
    env=bytearray(app.mod.C2H)
    start=app.mod.PREFIX
    env[start:start+len(tile)]=tile
    end=start+32+((len(tile)+7)//8)*8
    env[end-32:end-16]=int(r['last_check128'],16).to_bytes(16,'little')
    struct.pack_into('<QHBBI',env,end-16,fid,len(tile),key,160,0x43383030)
    struct.pack_into('<IIQ',env,len(env)-16,0x37525043,end,0)
    ct.memmove(op,bytes(env),len(env))
    app.lpc7.FRAME.pack_into(request,0,ip,op,fid,1,2,0,783360,131072)
    return 0


def replay_snapshot(fd,sub,previous):
    assert fd==9384
    j=len(checked)
    r=rtl[j]
    fid=app.ddr_reader._completion(sub,previous)
    assert fid==int(r['frame_id'])
    assert previous==(checked[-1] if checked else previous_generation)
    words={0:0x3743504c,9:16,1:2,14:0,12:fid&0xffffffff,13:fid>>32}
    for index,k in enumerate(('generation','prior','written','verified','replies','max_latency','read_wait','write_wait'),32):
        words[index]=int(r[k])
    # A single reader session covers both mock streams.
    words[32]+=offset
    result=app.ddr_reader.t._sample(words.__getitem__,fid,previous)
    checked.append(result['generation'])
    return result


gain9=[]
previous_generation=None
with tempfile.TemporaryDirectory(dir=C/'build') as tmp:
    for detect in (False,True):
        name='boardH-refresh-full' if detect else 'boardH-tuned-full'
        t=app.Trial(name,'02',480,30,30)
        seen=[];checked=[]
        offset=previous_generation or 0
        with patch.object(app,'E',Path(tmp)),patch.object(app.fcntl,'ioctl',replay_ioctl), \
             patch.object(app.ddr_reader,'snapshot',replay_snapshot),patch.object(app,'input_record',lambda t:meta):
            previous_generation=app.execute(9384,t,'simulation',None,previous_generation)
            assert previous_generation==offset+30 and len(checked)==len(seen)==30
            assert len(set(seen))==1 and (t.target/'stream.obu').read_bytes()==packet_stream
            result=json.loads((t.target/'encode.json').read_text())
            assert result['gain_code']==9 and result['keys']==[0] and result['auto_cut']==detect
            assert result['period']==(90 if detect else 30)
            with (t.target/'stream.csv').open() as trace:
                output=list(app.csv.DictReader(trace))
            for i,(a,b) in enumerate(zip(rtl,output,strict=True)):
                for k in ('frame','frame_id','key','last_check128','bytes','q','read_wait','write_wait'):
                    assert a[k]==b[k],k
                assert int(b['snapshot_ns'])>0 and int(b['generation'])==offset+i+1
            gain9.append(dict(group=name,pictures=len(seen),period=result['period'],auto_cut=detect,
                              gain_code=9,obu_sha256=result['obu_sha256'],last_generation=previous_generation))
# Separately exercise an actual threshold crossing and the 90-picture cap.
for auto,expected in [(True,[0,45,135]),(False,[0,30,60,90,120])]:
    policy=app.KeyPolicy(period=90 if auto else 30,auto_cut=auto)
    light,dark=bytes([220])*size,bytes([16])*size
    keys=[]
    for i in range(140):
        key=policy.select((854,480),dark if i<45 else light)
        if key:keys.append(i)
        policy.accept((854,480),key)
    assert keys==expected
'''


def test(source):
    text=sub(source,'paired_capture','cadence_capture',2)
    text=sub(text,'paired-test.json','cadence-test.json')
    text=sub(text,'data=dict(policy=',EXTRA+'\ndata=dict(planned=33,full_pictures=29700,gain9=gain9,motion_rtl=motion,\n          gain9_fixture="Archived H OBU and AXI counters, rebuilt LPC7 responses and synthetic BAR",\n          policy=')
    text=sub(text,"C/'build/cadence_capture.py',C/'build/paired_submit.py'",
             "C/'build/cadence_capture.py',C/'build/cadence_session.sh',C/'lpc7h.py',C/'build/paired_submit.py'")
    return sub(text,"for x in receipts),'mocked transactions'","for x in receipts+gain9),'mocked transactions'")


def generate():
    receipt=json.loads((H/'results/paired-test.json').read_text())
    if receipt['status']!='PASS' or receipt['policy']!=sha(H/'bench/key_policy.py'):
        raise ValueError('H paired source was not verified')
    for name,expected in receipt['files'].items():
        if sha(ROOT/name)!=expected:raise ValueError('stale H receipt '+name)
    if sha(H/'bench/key_policy.py')!=sha(ROOT/'F/bench/key_policy.py'):
        raise ValueError('H and F key policies differ')
    original=(BUILD/'paired_session.sh').read_text()
    session=sub(original,'H/build/paired_capture.py','H/build/cadence_capture.py',2)
    if 'python3 -B G/audit.py' not in session:raise ValueError('missing LPDDR4 audit')
    subprocess.run(['bash','-n'],input=session,text=True,check=True)
    outputs={'cadence_session.sh':session,
             'cadence_capture.py':capture((BUILD/'paired_capture.py').read_text()),
             'cadence_test.py':test((BUILD/'paired_test.py').read_text())}
    for name,text in outputs.items():
        if name.endswith('.py'):compile(text,name,'exec')
    for name,text in outputs.items():
        path=BUILD/name
        if not path.is_file() or path.read_text()!=text:path.write_text(text)
        print(sha(path),path.relative_to(ROOT))


if __name__=='__main__':generate()
