"""Require a matched native source path, a verified controller, and the full LPDDR-specific timing report."""
from pathlib import Path
import argparse,difflib,subprocess,json,sys
from hashlib import sha256
ROOT=Path(__file__).resolve().parents[1]
def sha(p):return sha256(p.read_bytes()).hexdigest()
def manifest(path):
    inputs={}
    for row in (path/'inputs.sha256').read_text().splitlines():
        h,name=row.split()
        assert name not in inputs and not name.startswith('/') and '..' not in Path(name).parts
        assert sha(path/name)==h
        inputs[name]=h
    return inputs
def controls(m):
    assert __debug__
    arch=m.parent.parent.name
    assert arch in 'GHK'
    base=ROOT/'E/build/map'
    assert sha(base/'inputs.sha256')=='6076ef5d08695f1ca122872fc41950df811221308ba9efe8b5e209c6c3b85c79'
    e=manifest(base)
    ctrl=ROOT/'G/build/map1'
    assert sha(ctrl/'inputs.sha256')=='5cb7622d4957648c07e2b8f7e08afc0018b5b76cde05bf484ffb6ae3fad824a2'
    bus=manifest(ctrl)
    t=manifest(m)
    codec=manifest(ROOT/'F/build/map') if arch=='H' else e
    shared={}
    pipelined=t['inputs/dma_bench_wide.sv']=='084ebf610f0fa24210d7cada876a2ab5f125fc37070b5757dfa7c3c548a0282b'
    revised=arch in 'HK' and (pipelined or t['inputs/dma_bench_wide.sv']=='a7a796b8494de654419a0200b38308f6115cb620befec3e9bd11ca7864a9528d')
    if revised:
        sys.path.insert(0,str(ROOT))
        from E.physical.release.prepare import patch
        prev=ROOT/arch/'build'/('map2' if arch=='H' else 'map')
        refs=manifest(prev)
        changed={k for k in set(t)|set(refs) if t.get(k)!=refs.get(k)}
        expected={'inputs/bridge.pdc','inputs/dma_bench_wide.sv'}
        if t['inputs/bridge.pdc']=='dec41bc3af58d1898b9871161b5c978bb16a66113a4ec723a7c2fd8ec88c47f9':
            pins={'pll_250':'1ba6eb56dd98583b465549cfbf3ea1152c087ea63de31aa5084da5097177865e',
                  'bridge_top':'b9c62d48b368b6d7925672b15eaf45cb08da858b7443825b6feb5e6a3959773c',
                  'board_top':'0c9ef1eb31e9444adb4b74cb748e4ab1c712d5e00883023af6ce96e2f8cc290f'}
            if m.name=='map6':
                from E.physical.tx.stage import patch as shorten
                assert pipelined
                before=manifest(m.parent/'map5')
                assert {k for k in set(t)|set(before) if t.get(k)!=before.get(k)}=={'inputs/board_top.sv','inputs/bridge_top.sv'}
                assert all(before['inputs/'+n+'.sv']==h for n,h in pins.items())
                assert (m/'inputs/bridge_top.sv').read_text()==shorten((m.parent/'map5/inputs/bridge_top.sv').read_text())
                pins.update(board_top='022311df6d15b48ab84d97b15feba2b8cdcefa7549c5aa7abf9856c6fd8eeffb',
                            bridge_top='0f3828088ecfc9c0bd2ae2994520e9de15540af0011514c55b350096f3e2c9e4')
            for name,h in pins.items():
                key='inputs/'+name+'.sv'
                assert t[key]==h
                expected.add(key)
        else:
            assert t['inputs/bridge.pdc']=='55ba70240988259456855cacbd83c0d72bdbe0d88cc1ef3bf0936ff44ce8113d'
        assert changed==expected,changed
        released=ROOT/arch/'build/release/rtl/dma_bench_wide.sv'
        assert released.read_text()==patch(prev/'inputs/dma_bench_wide.sv')
        if pipelined:
            from E.physical.dma.stage import patch as optimize
            assert 'inputs/pll_250.sv' in expected
            assert (m/'inputs/dma_bench_wide.sv').read_text()==optimize(released)
        else:assert (m/'inputs/dma_bench_wide.sv').read_text()==released.read_text()
    for k in ('inputs/dma_bench_wide.sv','inputs/lpc7_encode.sv'):
        early=(base/k).read_text().splitlines()
        current=(m/k).read_text().splitlines()
        if not (revised and k=='inputs/dma_bench_wide.sv'):
            assert t[k]==bus[k] and not any(x.startswith('- ') for x in difflib.ndiff(early,current))
        shared[k]=dict(sha256=t[k],inserted=len(current)-len(early))
    for k in ('pcie_ep','pll_250','dma_bench','dma_bar','stream_cdc','result_cdc','pilot_packets','pilot_cdc','pilot_spool'):
        if k=='pll_250' and revised and 'inputs/pll_250.sv' in expected:continue
        assert e[f'inputs/{k}.sv']==t[f'inputs/{k}.sv'],k
    checks=[]
    for name in ('fpv_last','last_stream','last_worker','av1_cdf_bank','av1_fixed_tile','av1_adaptive_tile','av1_residual_tile','av1_dct_coeff_tokens','av1_tile_coeff_queue','quant_lane','entropy_step','tile_bytes','generated_dct','su65_shared_fdct','su65_shared_transforms'):
        k='inputs/'+name+'.sv'
        assert codec[k]==t[k],k
        checks.append(name)
    for k in ['inputs/last_ram.sv','inputs/pilot_scaler.sv']:assert k not in t
    assert t['inputs/lpddr4_mc.sv']==bus['inputs/lpddr4_mc.sv']
    if arch=='H':
        for name in ('motion_cache','fpv_mv_syntax','aligned_sad','strip_store'):
            k='inputs/'+name+'.sv';assert codec[k]==t[k]
    sim=json.loads((ROOT/arch/'verify/results.json').read_text())
    if revised:
        phase='dma' if pipelined else 'release'
        match=json.loads((ROOT/arch/f'results/{phase}.json').read_text())
        assert match['status']=='PASS' and match['binary']==sha(ROOT/arch/f'build/sim-{phase}/obj/Vprobe')
        assert match['controls']==sha(ROOT/arch/'verify/results.json')
        assert set(match['shared'])==set(sim['shared'])
        assert {e['height'] for e in match['checks']}==({360,480,540,720,1080} if arch=='K' else {360,480})
        assert all(e['pictures']==5 for e in match['checks'])
        sim=match
    for k,h in sim['shared'].items():assert t[f'inputs/{k}']==h,k
    return dict(matched_codec=checks,control=shared,arch=arch,sha256=sha(m/'inputs.sha256'))
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--map',type=Path,required=True)
    args,others=ap.parse_known_args()
    r=subprocess.run([sys.executable,'-B',ROOT/'E/physical/report.py',*sys.argv[1:]],stdout=subprocess.PIPE,check=False)
    data=json.loads(r.stdout)
    try:data['provenance']=controls(args.map.resolve())
    except Exception as exc:
        data['issues'].append('Control provenance '+repr(exc));data['status']='FAIL_OR_INCOMPLETE'
    print(json.dumps(data,indent=2))
    sys.exit(int(r.returncode!=0 or data['status']!='PASS_IN_SCOPE'))
