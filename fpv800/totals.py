"""Equal-scene results, pooled frame tails and vision counts. Reject unmatched inputs."""
from sweep import *
from vision.score import summarize
from collections import defaultdict
from statistics import mean
import math
D=ROOT/'reports'
def jread(p):return json.loads(p.read_text())
def savecsv(path,rows):
    if not rows:return
    with path.open('w') as f:
        writer=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for d in rows for k in d)))
        writer.writeheader();writer.writerows(rows)
def collect(group):
    rows=[]
    for p in (E/group).glob('*/*/score.json'):
        row=jread(p)
        d=p.parent
        meta=jread(d/'encode.json')
        tt=jread(d/'scores.json')
        assert sha(d/'stream.obu')==row['stream_sha256']
        assert all(j<=k for name in ('held','d33','d50','d67') for k,j in enumerate(tt[name+'_source']))
        row.update(group=group,first=meta['start'],native_sha256=meta['native_sha256'],core_equal=meta.get('same_as_core'),encode_skips=row.get('encode_skips',0))
        if group=='sim':
            trace=jread(d/'path.json')
            row.update(path_vmaf=mean(trace['d50_vmaf']),path_ssim=mean(trace['d50_ssim']),path_ms=trace['service_ms'],
                path_d50_late=trace['d50_late'],path_d50_blank=trace['d50_blank'],path_d50_unused=trace['d50_unused'])
            if row['height']!=1080:
                q=E/'native'/f"{row['scene']}-{row['height']}.json"
                if q.exists():
                    data=jread(q)
                    row['native_vmaf']=mean(data[row['arch']]['vmaf'])
                    row['native_ssim']=mean(data[row['arch']]['float_ssim'])
                    row['resample_vmaf']=mean(data['resample']['vmaf'])
            else:row.update(native_vmaf=row['held_vmaf'],native_ssim=row['held_ssim'])
        if group.startswith(('board','confirm')):
            rows_hw=list(csv.DictReader((d/'stream.csv').open()))
            sessions=sum(int(x['requests']) for x in rows_hw)
            secs=meta.get('wall_s',row['frames']/30)
            row.update(dma_p95=meta['dma_p95'],actual_fps=meta['actual_fps'],sessions=sessions,
                h2c_MBps=sessions*3.13344/secs,c2h_MBps=sessions*.524288/secs)
            elapsed=(int(rows_hw[-1]['done_ns'])-int(rows_hw[0]['start_ns']))*1e-9 if not meta.get("live",False) else secs
            row.update(observed_h2c_MBps=sessions*3.13344/elapsed,observed_c2h_MBps=sessions*.524288/elapsed,
                observed_ref_MBps=(row['read_MBps']+row['write_MBps'])*secs/elapsed,
                observed_kbps=row['kbps']*secs/elapsed,throughput_fps=len(rows_hw)/elapsed)
            c=meta.get('capture',{})
            if c:row.update(usb_incomplete=c['incomplete_usb_slots'],gaps=c['source_gaps'],camera_fps=c['source_fps'],wall_s=meta['wall_s'])
        rows.append(row)
    rows.sort(key=lambda r:(r['arch'],r['height'],-r['fps'],r['scene']))
    return rows
def group_rows(rows):
    grouped=defaultdict(list)
    for row in rows:
        if row['scene']!='cam':grouped[row['group'],row['arch'],row['height'],row['fps']].append(row)
    results=[]
    for (group,a,h,r),batch in grouped.items():
        if len(batch)!=16:continue
        assert [x['scene'] for x in batch]==list(SCENES)[:-1]
        out=dict(group=group,arch=a,height=h,fps=r)
        def avg(k):return mean(q[k] for q in batch)
        def total(k):return sum(q[k] for q in batch)
        for k in ('held_vmaf','held_ssim','d50_vmaf','d50_ssim','kbps','encoded_fps','selected_vmaf','native_vmaf','native_ssim','resample_vmaf','service_ms',
                  'read_MBps','write_MBps','path_vmaf','path_ssim','path_ms','h2c_MBps','c2h_MBps','actual_fps','observed_h2c_MBps','observed_c2h_MBps','observed_ref_MBps','observed_kbps','throughput_fps'):
            if all(k in x for x in batch):out[k]=avg(k)
        out['pov_vmaf']=mean(q['held_vmaf'] for q in batch[:4])
        out['pov_d50']=mean(q['d50_vmaf'] for q in batch[:4])
        out['pov_ssim']=mean(q['held_ssim'] for q in batch[:4])
        out['worst_kbps']=max(q['peak_kbps'] for q in batch)
        out['worst_bytes']=max(q['peak_bytes'] for q in batch)
        out['floor_scenes']=sum(q['held_vmaf']<1 for q in batch)
        for key in ('frames','coded','planned_skips','window_fail','over_picture','decoder_drops','sessions','path_d50_late','path_d50_blank','path_d50_unused'):
            if key in batch[0]:out[key]=total(key)
        for v in ('33','50','67'):
            for k in ['late','blank','unused','fresh','repeats']:
                key=f'd{v}_{k}'
                out[key]=total(key)
        out.update(summarize(batch))
        out['article_ref']=batch[-1]['word_ref']; out['article_match']=batch[-1]['word_match']
        out['tracking_pov']=summarize(batch[:4])['tracking']
        out['camera_excluded']=True
        paths=[E/group/f'{a}-{h}p{r}'/q['scene'] for q in batch]
        tt=[jread(p/'scores.json') for p in paths]
        def quant(data,key,k):return float(np.percentile([x for z in data for x in z[key]],k))
        out.update(p95_ms=quant(tt,'service_ms',95),p50_ms=quant(tt,'service_ms',50),
            delay_p95=quant(tt,'delay_ms',95),delay_p50=quant(tt,'delay_ms',50),
            capacity_fps=1000/avg('service_ms'),ref_MBps=avg('read_MBps')+avg('write_MBps'))
        if group=='sim':
            rr=[jread(p/'path.json') for p in paths]
            out.update(path_delay_p95=quant(rr,'delay_ms',95),path_pov=mean(x['path_vmaf'] for x in batch[:4]))
        if group.startswith(('board','confirm')):
            out['dma_ms_p95']=float(np.percentile([float(q['dma_ms']) for d in paths for q in csv.DictReader((d/'stream.csv').open())],95))
            out['core_matches']=sum(x['core_equal'] is True for x in batch)
            delivered=summarize([x['deadline_tasks'] for x in tt])
            out.update({'d50_'+k:v for k,v in delivered.items()})
        results.append(out)
    return results
def main(groups):
    rows=[]
    for cohort in groups:
        rows+=collect(cohort)
    D.mkdir(exist_ok=True)
    savecsv(D/'scenes.csv',rows)
    savecsv(D/'camera.csv',[q for q in rows if q['scene']=='cam'])
    report=group_rows(rows)
    savecsv(D/'profiles.csv',report)
    (D/'profiles.json').write_text(json.dumps(report,indent=1))
    for q in report:
        print(q['group'],q['arch'],q['height'],q['fps'],*[f'{q[k]:.3f}' if k in q else '—' for k in ('kbps','native_vmaf','held_vmaf','held_ssim','pov_vmaf','d50_vmaf','path_vmaf','tracking','object_recall','text_recall','delay_p95','d50_late')])
if __name__=='__main__': main(sys.argv[1:] or ['sim','alt','extended','q120','q240','key6','prefilter','board','board-extended','board-live'])
