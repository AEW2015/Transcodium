"""Audit common first 30 samples of 16 H fine trials. Scenes 01/02 use the
first 30 measurements of the 90-frame runs. The VMAF motion2 feature can see
frame 30 when scoring their final tick. The encoder never sees future frames.
"""
from aggregate import ROOT,load,save
import statistics as st,hashlib,json
def audit():
    table=[]
    for i in range(1,17):
        s=f'{i:02}';n=90 if i<=2 else 30
        p=ROOT/f'mixtwo-5-{s}-{n}-g1-aq15'
        meta=json.loads((p/'results.json').read_text())
        assert hashlib.sha256((p/'stream.csv').read_bytes()).hexdigest()==meta['trace_sha256']
        assert (meta['gain'],meta['cost'],meta['aq'],meta['scene'])==(1,5,15,s)
        assert meta['pictures']==n and meta['last_bytes']==487424*n and meta['failed_windows']==meta['over_cap']==0
        assert meta['windows']==n-29 and meta['peak_frame_bytes']<=3333 and meta['max_rolling_bytes']<=100000
        rows=load(p/'stream.csv')
        assert len(rows)==n
        for j,r in enumerate(rows):
            assert int(r['frame'])==j and int(r['generation'])==j+1
            assert int(r['prior'])==(0 if int(r['key']) else 15232)
            assert int(r['verified'])==int(r['written'])==15232
            assert int(r['bytes'])<=3333
            assert int(r['frame_id'])==((1<<56)|(int(r['key'])<<61)|(1<<48)|(5<<44)|(15<<40)|(i<<24)|j)
            if j>=29:assert sum(int(q['bytes']) for q in rows[j-29:j+1])==int(r['window_bytes'])<=100000
        rows=rows[:30]
        base=ROOT/f'base-0-{s}-30'
        bmeta=json.loads((base/'results.json').read_text())
        if n==30:
            assert bmeta['source_sha256']==meta['source_sha256'] and bmeta['filtered_sha256']==meta['filtered_sha256']
        b=load(base/'stream.csv')
        for field in ('frame','key','axi_bytes'):
            assert [r[field] for r in rows]==[r[field] for r in b]
        out=dict(scene=s,receipt=p.name,frames=30,trace_sha256=meta['trace_sha256'])
        for k in ('vmaf','neg','ssim','psnr_y','psnr_cb','psnr_cr'):
            out[k]=st.mean(float(r[k]) for r in rows)
        for k in ('service_ms','delay_ms'):
            out['p95_'+k]=st.quantiles([float(r[k]) for r in rows],n=100,method='inclusive')[94]
        out.update(late=sum(float(r['delay_ms'])>50 for r in rows),peak_bytes=max(int(r['bytes']) for r in rows),
                   bps=sum(int(r['bytes']) for r in rows)*8,axi_MBps=sum(int(r['axi_bytes'])for r in rows)*1e-6,
                   fine_count=sum(int(r['strips'])for r in rows),moved=sum(int(r['moved'])for r in rows))
        table.append(out)
    save('fine-suite.csv',table)
    summary={k:st.mean(r[k] for r in table) for k in ('vmaf','neg','ssim','psnr_y','psnr_cb','psnr_cr','bps','axi_MBps')}
    summary.update(peak_bytes=max(r['peak_bytes'] for r in table),peak_bps=max(r['bps'] for r in table),late=sum(r['late']for r in table),
                   frames=480,decoded_last_bytes=480*487424,additional_flight_frames=120,overall_rolling_windows=136)
    (ROOT/'fine-suite.json').write_text(json.dumps(summary,indent=2))
    print(json.dumps(summary))
if __name__=='__main__':audit()
