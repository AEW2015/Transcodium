#!/usr/bin/env python3
"""Stage an optional K adaptive trial. This script never opens a device.

From fpv800, run python3 -B E/bench/tuned_k.py followed by
the camera notebook Python with -B K/build/cadence_test.py.
The session script takes K, route, map, SHA-256, --only-full in that order
after the primary session succeeds and its board restoration is verified.
"""
from hashlib import sha256
from pathlib import Path
import json
import subprocess

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT/'K/build'
POLICY = 'J/build/cadence_policy.py'
PINNED = {
    'K/results/paired-test.json': '5cd9136ea620ba11ada8152961f5b2a6342491daee319a80f50451801a0e7749',
    'K/build/paired_test.py': '29586e3fe0d38f8e1cc6f157740f467c04789e6b89a1d044ab2411ac364bfb99',
    'K/build/paired_session.sh': '95ce6b17455b341cc6d1c5aaa3b9d4d75521a9278cde340cb306373795d2fddf',
    'K/lpc7k.py': '6a2b36c1979e3ef0250f06132326cef914b51038a93920f7f05bac71f6a91d37',
    POLICY: 'ce12dccd75a333aa9ac5725751dfbea98b7604c2076d4bb9878df3434ed68736',
}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def replace(text, before, after):
    if text.count(before) != 1:
        raise ValueError('Expected one occurrence of '+repr(before))
    return text.replace(before, after)


def capture():
    source = (BUILD/'paired_capture.py').read_text()
    source = source[:source.index('def trials(')] + """def trials(full=True):
    # File-only experiment. The camera branch is exercised by archived mocks.
    for h in (480,540):
        for row in SUITE:
            yield Trial('boardK-refresh-full',row['id'],h,30,int(row['frames']))

from K.build.cadence_policy import KeyPolicy

""" + source[source.index('def input_record('):]
    source = source.replace('boardK-full','boardK-refresh-full')
    source = source.replace('K/bench/key_policy.py','K/build/cadence_policy.py')
    start = source.index('    cadence=KeyPolicy(')
    end = source.index('    frames=[]',start)
    source = source[:start] + """    assert t.group in ('boardK-refresh-full','mock') and h in (480,540) and rate==30
    assert not t.live or t.group=='mock'
    cadence=KeyPolicy(period=90,auto_cut=True)
    gain=0
""" + source[end:]
    start = source.index("        if t.group=='boardK-repair':")
    source = source[:start] + source[source.index('        key=cadence.select',start):]
    start = source.index("    if t.group=='boardK-repair':")
    source = source[:start] + """    stats.update(period=cadence.period,auto_cut=cadence.auto_cut)
    assert stats['keys'][0]==0 and all(0<b-a<=90 for a,b in zip(stats['keys'],stats['keys'][1:]+[len(frames)]))
""" + source[source.index('    if t.live:',start):]
    start = source.index("    ap.add_argument('--full'")
    end = source.index("    if a.preflight:",start)
    source = source[:start] + """    ap.add_argument('--only-full','--full',action='store_true',required=True,
                    help='All 32 complete video trials, 480p and 540p, no live camera')
    a=ap.parse_args()
    if not __debug__:raise RuntimeError('verification requires assertions')
    assert sha(a.route/'routed.bit')==a.digest
    run=list(trials())
    assert len(run)==len(set(t.target for t in run))==32 and sum(t.n for t in run)==29700
    assert all(t.group=='boardK-refresh-full' and not t.live and t.idx!='cam' for t in run)
    receipt=json.loads((ROOT/'K/results/cadence-test.json').read_text())
    assert receipt['status']=='PASS'
    assert receipt['policy']==sha(ROOT/'K/build/cadence_policy.py')==sha(ROOT/'J/build/cadence_policy.py')
    for f,sha256 in receipt['files'].items():
        assert sha(ROOT/f)==sha256, f
""" + source[end:]
    start = source.index("        assert len(run)==")
    source = source[:start]+source[source.index("        verify_inputs(run)",start):]
    for field in ('snapshot_ns=snapshot_ns,**telemetry','previous_generation=execute(',
                  'with ddr_reader.session():','cadence.accept((w,h),key)',
                  'assert PROOF.read_text().strip()','os.O_NOFOLLOW','fcntl.LOCK_NB'):
        if source.count(field)!=1:
            raise ValueError('lost capture protection '+field)
    return source


# An archived control-camera response proves actual packet and LAST extraction.
# The distinct native window below exercises request preparation and telemetry
# across cuts and periodic keys. It does not score synthetic replies.
WINDOW = """
    import struct
    windows=[]
    for h in (480,540):
        w=app.GEOM[h]
        full=next(t for t in planned if t.idx=='01' and t.height==h)
        n=170
        size=w*h*3//2
        with full.native.open('rb') as stream:
            pictures=stream.read(size*n)
        assert len(pictures)==size*n
        expected_hash=app.hashlib.sha256(pictures).hexdigest()
        # Match the already committed native cadence of E480 or J540 Bando.
        case='E' if h==480 else 'J'
        previous=app.E/f'board{case}-refresh-full/{case}-{h}p30/01/encode.json'
        prior=json.loads(previous.read_text())
        assert prior['native_sha256']==app.input_record(full)['native_sha256']
        expected=[i for i in prior['keys'] if i<n]
        assert expected==[0,14,76,166]
        seen=[]
        checked=[]
        folder=C/f'verify/build/camera-{h}'
        mock_envelopes=[(folder/f'{i}.env').read_bytes() for i in (1,0)]
        class NativeWindow:
            def read_bytes(self):return pictures
        def host_submit(fd,cmd,request=None,mutable=None):
            assert fd==9384
            if cmd==app.lpc7.LPC7_RESET:return 0
            assert cmd==app.lpc7.LPC7_FRAME and mutable
            ip,op,fid,*tail=app.lpc7.FRAME.unpack(request)
            j=len(seen)
            assert not any(tail) and j<n
            key=j in expected
            assert fid==(((int(h==540)+1+32*int(key))<<56)|(1<<24)|j)
            seen.append(ip)
            assert ct.string_at(ip,3133440)==app.mod.pack(memoryview(pictures)[j*size:(j+1)*size],w,h)
            # Synthetic identity only. The tile bodies are placeholders for
            # packet-format validation, never decoded or reported as hardware.
            env=bytearray(mock_envelopes[int(key)])
            end=struct.unpack_from('<I',env,len(env)-12)[0]
            struct.pack_into('<Q',env,end-16,fid)
            ct.memmove(op,bytes(env),len(env))
            app.lpc7.FRAME.pack_into(request,0,ip,op,fid,1,2,0,783360,131072)
            return 0
        trial=app.Trial(full.group,full.idx,h,30,n)
        with (patch.object(app.ddr_reader,'snapshot',fake_snapshot), patch.object(app,'E',Path(tmp)),
              patch.object(app,'path',return_value=NativeWindow()), patch.object(app.fcntl,'ioctl',host_submit),
              patch.object(app,'input_record',return_value={'native_sha256':expected_hash})):
            previous_generation=app.execute(9384,trial,'mock-transport',None,previous_generation)
            assert previous_generation==checked[-1] and len(checked)==len(seen)==n and len(set(seen))==1
            meta=json.loads((trial.target/'encode.json').read_text())
            assert meta['period']==90 and meta['auto_cut'] is True and meta['gain_code']==0
            assert meta['native_sha256']==expected_hash and meta['source_frames']==list(range(n))
            assert meta['keys']==expected and meta['policy_sha256']==app.sha(C/'build/cadence_policy.py')
            with (trial.target/'stream.csv').open() as trace:
                rows=list(app.csv.DictReader(trace))
            assert [int(r['generation']) for r in rows]==checked
            assert all(int(r['snapshot_ns'])>0 and int(r['done_ns'])>=int(r['ioctl_end_ns']) for r in rows)
            assert all((int(r['prior_beats'])==0)==(j in expected) for j,r in enumerate(rows))
            windows.append(dict(height=h,scene=trial.idx,pictures=n,keys=expected,native_sha256=expected_hash,
                                generation_start=checked[0],generation_end=checked[-1]))
"""


def test():
    source = (BUILD/'paired_test.py').read_text().replace('paired_capture','cadence_capture')
    source = source.replace('bench/key_policy.py','build/cadence_policy.py')
    source = replace(source,'for h in (480,360,540,720,1080):','for h in (480,540):')
    source = replace(source,'receipts=[]',"""planned=list(app.trials())
assert len(planned)==len(set(t.target for t in planned))==32
assert all(t.reference is None and not t.live and t.idx!='cam' and t.rate==30 for t in planned)
for h in (480,540):
    scope=[t for t in planned if t.height==h]
    assert len(scope)==16 and sum(t.n for t in scope)==14850
    assert [t.idx for t in scope]==[f'{i:02}' for i in range(1,17)]
    for t in scope:
        assert t.native.stat().st_size==app.GEOM[h]*h*3//2*t.n
        assert len(app.input_record(t)['native_sha256'])==64
assert app.sha(C/'build/cadence_policy.py')==app.sha(C.parent/'J/build/cadence_policy.py')
receipts=[]""")
    source = replace(source, 'data=dict(policy=', WINDOW + """
data=dict(trials=len(planned),pictures_planned=sum(t.n for t in planned),
          host_windows=windows,window_scope='Native request bytes and schedule only, synthetic completion and BAR data',
          policy=""")
    source = replace(source, "C.parent/'J/ddr/telemetry.py'", """C.parent/'J/ddr/telemetry.py',
              C/'build/cadence_session.sh',C/'build/cadence_policy.py',C/'build/cadence_test.py',
              C/'lpc7k.py',C/'verify/check_last.py',C/'verify/camera-results.json',
              C.parent/'J/build/cadence_policy.py',C.parent/'E/bench/tuned_k.py',
              C.parent/'C/results/inputs.csv',C.parent/'E/results/inputs540.csv',
              C.parent/'reports/manifest.csv',C.parent/'B/encode.py'""")
    source = replace(source, "(C/'results/paired-test.json').write_text(json.dumps(data,indent=2))",
                     """target=C/'results/cadence-test.json'
receipt=json.dumps(data,indent=2)
if target.exists():assert not target.is_symlink() and target.read_text()==receipt
else:
    with target.open('x') as f:f.write(receipt)""")
    return replace(source, "'mocked transactions'", "'archived transactions and',sum(x['pictures'] for x in windows),'host-only submissions'")


def main():
    if not __debug__:
        raise RuntimeError('verification requires assertions')
    paired=json.loads((ROOT/'K/results/paired-test.json').read_text())
    assert paired['status']=='PASS' and paired['policy']==digest(ROOT/'K/bench/key_policy.py')
    for name, value in {**paired['files'],**PINNED}.items():
        if digest(ROOT/name)!=value:
            raise ValueError('review changed source '+name)
    session=(BUILD/'paired_session.sh').read_text()
    assert session.count('K/build/paired_capture.py')==2
    session=replace(session.replace('paired_capture.py','cadence_capture.py'),
                    'session-paired$arch-', 'session-cadence$arch-')
    session=replace(session,'shift 4\n','shift 4\n[[ $# == 1 && ( $1 == --only-full || $1 == --full ) ]]\n')
    outputs={'cadence_policy.py':(ROOT/POLICY).read_text(),
             'cadence_capture.py':capture(),'cadence_test.py':test(),'cadence_session.sh':session}
    for name,src in outputs.items():
        path=BUILD/name
        if path.is_symlink() or (path.exists() and path.read_text()!=src):
            raise FileExistsError(path)
        if name.endswith('.py'):compile(src,str(path),'exec')
        else:subprocess.run(['bash','-n'],input=src,text=True,check=True)
    for name,src in outputs.items():
        path=BUILD/name
        if not path.exists():
            with path.open('x') as f:f.write(src)
        print(digest(path),path.relative_to(ROOT))


if __name__=='__main__':
    main()
