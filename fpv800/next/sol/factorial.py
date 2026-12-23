"""Matched gain+price × allocation screen. Verify the independent AQ-only control."""
from report import ROOT,OUT,read,rows,dump,st
import json
scene_ids=('01','02')
columns=['vmaf','neg','float_ssim','kbps']
def from_sol(scene,tag):
    d=OUT/(tag+'-90')/scene
    m=read(d/'encode.json')
    r=rows(d/'frames.csv')
    f=[[int(z[k]) for k in ('frame','key','bytes','cycles','first')]+[float(z[k]) for k in ('vmaf','neg','float_ssim')] for z in r]
    return m,f
def from_astra(scene,code):
    m=read(ROOT/'next/astra/results'/f'rt{code}-{scene}-90.json')
    return m,m['rows']
def main():
    table=[];factors=[];data={}
    for scene in scene_ids:
        baseline=from_sol(scene,'a0g5c0')[0]
        for a in (0,9):
            b,rr=from_sol(scene,f'a{a}g5c0')
            other,pr=from_astra(scene,a)
            assert rr==pr
            assert all(b[k]==other[k] for k in ('decoded_sha256','obu_sha256','frame_record_hashes_sha256'))
        for gain,cost,aq in ((5,0,0),(1,5,0),(5,0,15),(1,5,15)):
            name=f'a{aq}g{gain}c{cost}'
            m,r=from_astra(scene,15) if gain==5 and aq==15 else from_sol(scene,name if aq or gain==5 else 'g1c5')
            assert all(m[k]==baseline[k] for k in ('native_sha256','conditioned_sha256'))
            assert len(r)==90 and all(z[0]==i for i,z in enumerate(r))
            assert [row[0] for row in r if row[1]]==baseline['key_frames']
            sizes=[row[2] for row in r]
            v=[st.mean(z[i] for z in r) for i in (5,6,7)]+[st.mean(sizes)*.24]
            data[scene,gain,aq]=v
            table.append(dict(scene=scene,gain=gain,cost=cost,aq=aq,**dict(zip(columns,v)),peak_bytes=max(sizes),
              peak_rolling=max(sum(sizes[i:i+30]) for i in range(61)),obu=m['obu_sha256']))
    for title,ids in [('flight',scene_ids),('01',('01',)),('02',('02',))]:
        def sub(target,start):
            return [st.mean(data[s,*target][k]-data[s,*start][k] for s in ids) for k in range(len(columns))]
        for contrast,t,s in [('motion_no_allocation',(1,0),(5,0)),('allocation_only',(5,15),(5,0)),
                             ('motion_at_allocation15',(1,15),(5,15)),('allocation_at_motion',(1,15),(1,0)),
                             ('joint_vs_control',(1,15),(5,0))]:
            factors.append(dict(scope=title,contrast=contrast,**{k:round(z,6) for k,z in zip(columns,sub(t,s))}))
    dump('factorial.csv',table);dump('contrasts.csv',factors)
    for r in factors[:5]:print(r)
if __name__=='__main__':main()
