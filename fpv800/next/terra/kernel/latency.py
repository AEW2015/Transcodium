"""Sensitivity, not an integrated FPGA latency estimate. Use previous-frame
skip counts, standalone kernel latency, and the measured AXI simulator trace.
"""
from pathlib import Path
import sys,json,statistics as st
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aggregate import save,load,ROOT
from timing import delivery
def main():
    proofs=[json.loads(p.read_text()) for p in ROOT.glob('*/kernel.json')]
    assert proofs and len(set(r['nominal_cycles']for r in proofs))==1
    cycles=proofs[0]['nominal_cycles']
    output=[]
    for scene in ['01','02']:
        rs=load(ROOT/f'mixcdef-5-{scene}-30-g1-aq9-cdef51/stream.csv')
        for lanes in (1,2,4):
            for model in ('ideal','first-five','serial'):
                duration=[]
                for j,r in enumerate(rs):
                    blocks=0 if int(r['key']) else 1792-int(rs[j-1]['skipped'])
                    if model=='ideal':blocks=0
                    if model=='first-five':blocks=min(280,blocks)
                    work=((4*blocks+lanes-1)//lanes)*cycles
                    duration.append(float(r['service_ms'])+work*.000012)
                delays=delivery(duration,[int(r['bytes']) for r in rs])
                output.append(dict(scene=scene,cores=lanes,assumption=model,cycles=cycles,frames=len(rs),
                    service_p95=st.quantiles(duration,n=100,method='inclusive')[94],
                    delay_p95=st.quantiles(delays,n=100,method='inclusive')[94],
                    late=sum(x>50 for x in delays)))
    save('cdef-latency.csv',output)
if __name__=='__main__':main()
