"""Diagnostic only. Compare H mix simulation and archived hardware checks, never open a device."""
from probe import *
import statistics as st
from collections import Counter

def read(p):return json.loads(p.read_text())
def save(p,data):p.write_text(json.dumps(data,indent=2)+'\n')
def diffseq(base,new):
    a,b=base[0],new[0]
    out={}
    for col in ('cycle','actual','target','hint','coeff_hash'):
        delta=[j for j in range(len(a)) if a[j][col]!=b[j][col]]
        out['first_'+col]=delta[0] if delta else ''
        out['count_'+col]=len(delta)
    x,y=base[1],new[1]
    rec=[j for j in range(1792) if x[272*j:272*(j+1)]!=y[272*j:272*(j+1)]]
    out['first_record']=rec[0] if rec else ''
    out['count_record']=len(rec)
    out['changed_samples']=sum(i!=j for i,j in zip(x,y))
    return out

def hardware(a,b,entry):
    pairs=[];sources={}
    for scene in (f'{j:02}' for j in range(1,17)):
        def load(label):
            d=ROOT/f'next/records/{label}-{entry}-full/{label[-1]}-480p30/{scene}'
            checks=read(d/'verified.json')
            for name in ('encode.json','stream.csv','audit.json','scores.json'):
                assert digest((d/name).read_bytes())==checks[name]
            m=read(d/'encode.json');v=read(d/'audit.json');r=rows(d/'stream.csv')
            assert m['native_sha256']==v['raw'] and v['submitted']==m['submitted_sha256']
            assert v['keys']==m['keys'] and len(r)==v['pictures']
            return m,r,st.mean(read(d/'scores.json')['held_vmaf'])
        (m,x,u),(n,y,v)=map(load,(a,b))
        for k in ('image','entry','native_sha256','submitted_sha256','keys','source_frames'):assert m[k]==n[k]
        assert len(x)==len(y)
        counts=Counter()
        prior_equal=True
        for row,other in zip(x,y):
            assert all(row[k]==other[k]for k in ('frame','frame_id','gain','q','key'))
            key=int(row['key']);same=row['last_check128']==other['last_check128']
            if key:
                if a.endswith('H'):assert int(row['prior_beats'])==int(other['prior_beats'])==0
                counts['keys']+=1
                counts['changed_keys']+=int(not same)
            else:
                counts['after_match']+=prior_equal
                counts['inter_new_diff']+=prior_equal and not same
                counts['after_diff']+=not prior_equal
                counts['inter_rejoin']+=not prior_equal and same
            prior_equal=same
            delta=abs(int(row['bytes'])-int(other['bytes']))
            counts['abs_byte_diff']+=delta;counts['changed_length']+=int(delta!=0)
            counts['changed_check']+=not same
        pairs.append(dict(run1=a,run2=b,scene=scene,pictures=len(x),**counts,held_vmaf_diff=u-v))
        sources[scene]=[x[:3],y[:3]]
    return pairs,sources

def main():
    assert __debug__
    assert set(os.sched_getaffinity(0))<={0,1,2,3} and os.nice(0)>=10
    all_pairs=[]
    for a,b,entry in [('pilotH','splitH','g001c5q15'),('pilotH','finalH','g001c5q15'),('baseF','guardF','g005c0'),('baseH','guardH','g005c0')]:
        data,sources=hardware(a,b,entry)
        if b=='splitH':observed=sources
        assert sum(q['pictures']for q in data)==14850
        assert all(q['inter_new_diff']==q['inter_rejoin']==0 for q in data)
        all_pairs.extend(data)
    write(HERE/'board.csv',all_pairs)
    meta=[];proofs=[];comp=[];taps=[]
    for label in ('pilotH','splitH'):
        lock=read(ROOT/f'next/link/{label}.json')
        assert digest((ROOT/'next/cad/H/mix/candidate.json').read_bytes())==lock['pinned']['next/cad/H/mix/candidate.json']
    for scene in ['04',*(f'{v:02}'for v in range(1,17)if v!=4)]:
        cases=[('phase1',dict(HOST_PHASE=1)),('phase0',{}),('phase2',dict(HOST_PHASE=2))]
        if scene=='04':
            cases+= [('phase1_again',dict(HOST_PHASE=1)),
                     ('one_cycle',dict(HOST_PHASE=1,HOST_CYCLE=366421,HOST_GAP=1)),
                     ('new_axi_seed',dict(HOST_PHASE=1,AXI_SEED=974581)),
                     ('axi_stress',dict(HOST_PHASE=1,AXI_GAP=6000))]
        n=3 if scene=='04' else 1
        traces={}
        results={}
        with tempfile.TemporaryDirectory(dir=HERE)as tmp:
            d=Path(tmp);source=prepare(d,scene,n)
            for name,opts in cases:
                out,seq,proof=run(d,name,*source,**opts)
                proofs.append(dict(scene=scene,**proof))
                for j,r in enumerate(out):
                    for label,real in zip(('pilotH','splitH'),observed[scene]):
                        obs=real[j]
                        assert int(obs['frame_id'])==r['frame_id']
                        r[label+'_match']=int(obs['last_check128']==r['check128'] and int(obs['bytes'])==r['bytes'])
                    meta.append(r)
                    c=diffseq(traces.get('phase1',seq)[j],seq[j])
                    assert not c['count_target']
                    comp.append(dict(scene=scene,case=name,frame=j,**c))
                    if scene=='04' and j==0:
                        taps.extend(dict(case=name,**seq[j][0][k]) for k in (1716,1717,1718))
                traces[name]=seq;results[name]=out
            if scene=='04':
                for j in range(n):
                    for key in ('obu_sha256','last_sha256','trace_sha256'):
                        assert results['phase1'][j][key]==results['phase1_again'][j][key]
                    for key in ('obu_sha256','last_sha256'):
                        assert results['phase1'][j][key]==results['new_axi_seed'][j][key]
                        assert results['phase0'][j][key]==results['one_cycle'][j][key]
                    assert results['phase1'][j]['splitH_match']==results['one_cycle'][j]['pilotH_match']==1
                    assert results['one_cycle'][j]['write_stalls']==results['phase1'][j]['write_stalls']==0
                before,after=(traces[k][0]for k in ('phase1','one_cycle'))
                c=diffseq(before,after)
                assert c['count_cycle']==1
                assert c['first_cycle']==c['first_actual']==c['first_hint']==c['first_coeff_hash']==c['first_record']==1717
                assert before[0][:1717]==after[0][:1717]
                assert int(after[0][1717]['source_wait'])-int(before[0][1717]['source_wait'])==1
                assert results['axi_stress'][0]['write_stalls']>0
                assert results['axi_stress'][0]['last_sha256']!=results['phase1'][0]['last_sha256']
        print('scene',scene,'ok',flush=True)
    write(HERE/'sim.csv',meta);write(HERE/'delta.csv',comp);write(HERE/'dispatch.csv',taps)
    save(HERE/'proof.json',dict(decoders=CODECS,frames=len(meta),checked_last_bytes=sum(p['last_bytes'] for p in proofs),
                binary=digest(BIN.read_bytes()),runs=proofs))
    print('total pictures',len(meta))
    for label in ['pilotH','splitH']:
        scenes={r['scene'] for r in meta if r['frame']==0 and r[label+'_match'] and r['case']in ('phase0','phase1','phase2')}
        print(label,'matched first keys',len(scenes),sorted(set(observed)-scenes))
if __name__=='__main__':main()
