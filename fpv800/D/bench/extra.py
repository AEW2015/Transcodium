"""Add the on-chip transfer experiment and the keyframe trials to the offline notebook."""
from pathlib import Path
import csv,shutil,json,hashlib
root=Path(__file__).resolve().parents[2]
out=root/'C/results'
def copy_inputs():
    for f in ('verification.json','summary.json','cut.json','headers.csv','clips.csv','recovery.csv'):
        shutil.copyfile(root/'D/keys'/f,out/('keys-'+f))
    for f in ('profiles.json','camera.csv','architecture.png','architecture.pdf','fpga-delivery.png','fpga-quality.png'):
        shutil.copyfile(root/'reports'/f,out/('ab-'+f))
    with (out/'implementation.csv').open('w') as f:
        for j,name in enumerate(['reports','C','D']):
            lines=(root/name/'implementation.csv').read_text().splitlines()
            f.writelines(line+'\n' for line in lines[int(j>0):])
    groups=['boardD-key1','boardD-key6','boardD-key15','boardD-repair','boardD-cut']
    full=json.loads((out/'keys-verification.json').read_text())
    host=json.loads((out/'paired-D-paired-test.json').read_text())
    proof=json.loads((out/'paired-D-trial-receipt.json').read_text())
    def sha(f):return hashlib.sha256(f.read_bytes()).hexdigest()
    for group in groups:
        for scene,data in full['reports'][group].items():
            d=root/'evidence'/group/'D-480p30'/scene
            r=json.loads((d/'encode.json').read_text())
            assert r['image']==data['image']==proof['sha256']
            assert r['policy_sha256']==host['policy']==sha(root/'D/bench/key_policy.py')
            assert r['runner']==sha(root/'D/build/paired_capture.py') and r['transfer']==sha(root/'D/build/paired_submit.py')
            assert r['obu_sha256']==data['obu_sha256']==sha(d/'stream.obu')
            assert r['trace_sha256']==data['trace_sha256']==sha(d/'stream.csv')
            assert r['keys']==data['keys']
def addenda(md,code):
    copy_inputs()
    md("""## Which pictures actually stand alone?

| Encoder feature | Published design and A | B | C and D |
| --- | --- | --- | --- |
| Spatial prediction | Every picture | DC on keys | DC on keys |
| Reconstructed references | None | One LAST | One LAST |
| Reference storage | None | Host DRAM | On the FPGA |
| Motion estimation | None | None | None |
| Motion vectors | None | Identity GLOBALMV, zero displacement | Identity GLOBALMV, zero displacement |
| Inter prediction | None | Same location in LAST | Same location in LAST |
| Independent pictures | Every picture | Normally every 30 at 30 fps | Normally every 30 at 30 fps, programmable on D |

A key picture includes a fresh sequence header, uses intra prediction and refreshes all decoder slots. Subsequent inter pictures read the previous reconstruction from slot 0 and refresh that slot. They code a residual at the same spatial location. The encoder stores just one reconstruction. A moving object must be described through that residual. The motion search experiment later in this report is a separate simulation.

D's host policy sends a key on startup, after loss of local reference validity, when changing size, at a scheduled interval or on a supplied recovery or cut event. It counts successfully encoded pictures. A source frame rejected before encoding can be skipped without losing decoder state. Dropping a transmitted reference is different. A receiver can decode subsequent packets while reconstructing the wrong pixels. The test supplies the events explicitly. A production system would need loss detection, a return path for requests and a way to limit repeated requests.

## Keyframe spacing at the same rate limit

Each policy ran on the same D image at 854 × 480 and 30 fps with Q index 160. Each of the 16 first-second windows starts fresh. The camera is excluded from these means. The rate limit applies to AV1 payload bytes, including the host headers. Intact scores are on the common 1080p source. The loss scores use the same time alignment with one missing picture, independently of the 50 ms link model.""")
    code("""policy=read('keyframes.json')
receipts=read('keys-verification.json')
recover=read('keys-summary.json')['groups']
protocol=read('key-protocol.json')
assert receipts['status']=='PASS' and not receipts['issues'] and not protocol['issues']
for f,h in receipts['outputs'].items():
    assert hashlib.sha256(Path('keys-'+f).read_bytes()).hexdigest()==h
hdr=rows('keys-headers.csv')
assert len(hdr)==receipts['totals']['pictures']
for r in hdr:
    k=int(r['key'])
    assert k==int(r['sequence_header'])==1-int(r['frame_type'])
    assert k or (r['ref_idx0']=='0' and r['refresh_flags']=='1')
clips=rows('key-clips.csv')
assert len(policy)==5 and len(clips)==80
for p in policy:
    g=recover[p['group']]
    assert p['keys']==g['keys'] and g['clips']==16 and p['coded']==g['frames']==480
    for field in ('held_vmaf','d50_vmaf','loss_vmaf','kbps'):
        avg=mean(float(r[field]) for r in clips if r['profile']==p['label'])
        assert math.isclose(p[field],avg,abs_tol=1e-7)
    assert math.isclose(p['kbps'],g['payload_bytes']*.008/16)
    assert math.isclose(p['key_share'],100*g['key_bytes']/g['payload_bytes'])
    p.update(recovered=g['recovered'],median_ms=g['median_recovery_ms'],unresolved=g['censored'])
print(receipts['streams'],'streams,',len(hdr),'headers,',receipts['totals']['keyframes'],'key pictures')
print('Fresh decoder starts after frame zero per decoder',receipts['totals']['restarts'])
name=[('label','Key schedule')]
table(policy,name+quality+[('d50_late','Late 50')])
table(policy,name+[('keys','Keys / 480'),('key_avg','Key bytes'),('inter_avg','Inter bytes'),('key_share','Key % of bytes'),('p95_ms','Ready p95 ms'),('delay_p95','Arrival p95 ms')])
table(policy,name+[('loss_vmaf','Loss VMAF'),('loss_ssim','Loss SSIM'),('recovered','Recovered / 16'),('median_ms','Median ms'),('unresolved','Unresolved')])
picture('keyframes.png')""")
    md("""### Why an independent key can look softer

The two stationary 480p camera runs contained 64 keys. Each key has to rebuild the entire picture within the per-picture budget. It has no previous detail to reuse. Average SSIM was 0.817 at the key and 0.940 three pictures later. The panels show one actual transition. The table pools the same positions over all 64 intervals. It measures the cost on this chart. A moving scene can behave differently.""")
    code("""phase=read('key-detail.json')
assert len(phase)==30 and sum(r['coded'] for r in phase)==1920
assert math.isclose(mean(r['held_vmaf'] for r in phase),next(r['vmaf'] for r in read('retest-camera.json') if r['arch']=='D' and r['height']==480))
picture('key-detail.jpg')
table(phase[:6]+[phase[-1]],[('offset','Frames since key'),('bytes','Mean bytes'),('held_vmaf','VMAF'),('held_ssim','SSIM'),('service_ms_p95','Ready p95 ms'),('delay_ms_p95','Arrival p95 ms')])""")
    md("""## What a lost picture does

The encoder ran on hardware. The loss happened offline. Remove the entire picture at index 9, repeat picture 8 for that display tick and feed the next packet to the decoder. Recovery requires an exact match to the uninterrupted decode of the same stream on every remaining picture, padding included. Both dav1d and libaom also restarted independently at each later key using only the suffix beginning at that packet. The requested key at 11 simulates a two-frame response. The measured interval is in source ticks. It excludes any radio round trip.

The next table uses separate three-second windows starting at source tick 405. For each loss index, start with an intact stream and remove just that picture. These windows contain keys at 0, 30 and 60. The key lost at 30 took a full second to recover. Losing the preceding inter picture took one tick. Recovery time depends on where the loss occurs. [Watch the replay at one-fifth speed](key-recovery.mp4).""")
    code("""ext=rows('extended-loss.csv')
assert len(ext)==48
losses=[]
for i in (9,29,30):
    sample=[r for r in ext if int(r['loss_frame'])==i]
    assert len({r['scene'] for r in sample})==16
    done=[r for r in sample if r['recovery_frame']!='']
    losses.append(dict(index=i,kind=sample[0]['lost_type'],total=len(done),earliest=min(int(r['recovery_frame']) for r in done),latest=max(int(r['recovery_frame']) for r in done),avg=mean(float(r['recovery_ms']) for r in done)))
table(losses,[('index','Lost index'),('kind','Type'),('total','Recovered / 16'),('earliest','Earliest frame'),('latest','Latest frame'),('avg','Mean ms')])
picture('recovery.jpg')""")
    md("""### A forced key at a scene change

Both runs use the same native Bando window. The source splice is at tick 45, or 450 in the file. One run keeps its original cadence and the other starts a new 30-frame interval at the cut. The cut scores use ticks 45–59. Only two of the first 45 decoded pictures were byte-identical across the separate runs. Timing-dependent byte feedback can change the stream even before the intervention. This single example demonstrates the trigger and cannot isolate a general quality benefit.""")
    code("""cut=read('keys-cut.json')
assert cut['status']=='PASS' and cut['forced_key']==45 and cut['equal_pictures_before_cut']==2
table(read('splice.json'),[('keys','Key positions'),('kbps','kb/s'),('worst','Peak 1 s'),('cut_vmaf','Cut VMAF'),('cut_ssim','Cut SSIM'),('held_vmaf','90-frame VMAF'),('late','Late 50')])""")
    md("""## How much does the sampling time matter?

The midpoint of a 30-frame clip coincides with a key in the 15-frame schedule. To reduce that bias, repeat tracking, detection and OCR at indices 2, 7, 12, 15 and 19. Tracking follows ten transitions from each start. These windows overlap, so the counts include repeated observations. All five policies met the modeled 50 ms deadline in the 16 short clips. The later task section details the proxy labels and reports the original midpoint check.""")
    code("""windows=rows('task-windows.csv')
multi=read('key-tasks.json')
assert len(windows)==400 and len(multi)==10
for p in multi:
    batch=[r for r in windows if r['group']==p['group'] and (p['scope']=='All 16' or int(r['scene'])<=4)]
    assert len(batch)==p['track_windows']==p['object_frames']==p['ocr_frames']
    for k in ['track','object','word']:
        for suffix in ('_match','_ref'):assert p[k+suffix]==sum(int(x[k+suffix]) for x in batch)
        p[k]=str(p[k+'_match'])+' / '+str(p[k+'_ref'])
    if p['scope']=='All 16':
        m=next(z for z in policy if z['group']==p['group'])
        assert m['d50_late']==0
        for k in ('track_match','object_match','word_match'):
            assert sum(int(x[k]) for x in batch if x['first']=='15')==m['d50_'+k]
table(sorted(multi,key=lambda p:p['scope']),[('scope','Content')]+name+[('track','Tracks'),('object','Detections'),('word','Words'),('tracking','Track rate'),('object_recall','Box recall'),('text_recall','Word recall')])""")
    md("""## Can local memory match host DRAM?

B sends a reconstructed picture back through the host. C moves it to the FPGA. Reusing host buffers reduces CPU work without changing C's bitstream image. D keeps the same encoder and redistributes the padding in the fixed PCIe transfer. Each 384-byte pixel record is followed by 256 neutral bytes. The FPGA starts returning 491,520 known zero bytes while it receives pixels. Actual result bytes follow input validation. The host checks that prefix and the completion marker. Neither padding nor the reference is sent on the 800 kb/s video link.

The first window contains 30 pictures per file. The second contains 90. B and original C are earlier hardware runs. C and D with reuse are separate physical retests. Input hashes match within each comparison. The 50 ms model adds ideal payload serialization to measured packet readiness. Replay fps counts unpaced hardware completions. A result above 30 means that stage has spare capacity.""")
    code("""paired=read('comparison.json')
newclips=read('retest-clips.json')
validation=read('retest-validation.json')
assert len(paired)==16 and len(newclips)==132
for v in validation:
    a=v['arch']
    assert v['trials']==69 and v['dropped']==v['over_rate']==0
    assert read(f'paired-{a}-last.json')['status']=='PASS' and not read(f'paired-{a}-protocol.json')['issues']
    for filename,digest in [('trial',v['sha256']),('rollback',counts['restored'])]:
        proof=read(f'paired-{a}-{filename}-receipt.json')
        assert proof['sha256']==digest and proof['load_verified'] and proof['exit']==0 and not proof['flash_programmed']
for p in paired:
    if p['host']!='reuse':continue
    subset=[v for v in newclips if v['group']==p['group'] and v['height']==p['height'] and v['scene']!='cam']
    assert len(subset)==16 and all(v['read_MBps']==v['write_MBps']==0 for v in subset)
    for k in ('held_vmaf','held_ssim','d50_vmaf','kbps'):
        assert math.isclose(p[k],mean(v[k] for v in subset),abs_tol=1e-7)
paired.sort(key=lambda p:(p['height'],p['window'],p['arch'],p['host']))
rowspec=[('window','Window'),('arch','FPGA'),('host','Host'),('height','Lines')]
table(paired,rowspec+quality)
table(paired,rowspec+[('throughput_fps','Replay fps'),('dma_median_ms','DMA median ms'),('p95_ms','Ready p95 ms'),('delay_p95','Arrival p95 ms'),('d50_late','Late 50'),('same_bytes','Identical to B / 16'),('mean_abs_delta_vmaf','Mean |Δ| vs B')])
picture('transport-map.png')
picture('radar-transport.png')""")
    md("""### Live camera with host buffer reuse

Each design captured 480p, 360p and 480p, with 960 validated inputs per run. Packet readiness starts at camera dequeue. Frame ID gaps precede the encoder and are counted separately. These chart recordings differ in time and scene detail. Use them to compare service and scheduling. The file windows above are the matched quality test. [Open the packet inspector](viewer.html) to step through the first 480p D recording.""")
    code("""newlive=read('retest-camera.json')
assert len(newlive)==4 and sum(x['frames'] for x in newlive)==5760
camcols=[('arch','FPGA'),('height','Lines'),('frames','Inputs')]
table(newlive,camcols+[('actual_fps','Output fps'),('kbps','kb/s'),('peak_kbps','Peak 1 s'),('ready_ms','Ready p95 ms'),('wire_ms','Arrival p95 ms'),('late','Late 50'),('unused','Unused'),('gaps','ID gaps'),('incomplete','Partial'),('skips','Skipped'),('decoder_drops','Decode drops')])
table(newlive,camcols+[('vmaf','VMAF'),('ssim','SSIM'),('d50_vmaf','50 ms VMAF'),('d50_ssim','50 ms SSIM'),('max_ready','Max ready ms'),('max_in_gap','Max input gap ms'),('max_wire_gap','Max arrival gap ms')])
picture('camera-D.jpg')""")
    md("""### Hardware coverage without counting replays twice

The initial C series includes its buffered camera repeats. The two 69-run retests cover the matched 30 fps recordings, including camera. The extra D trials add four alternative schedules on all 16 clips and a single forced cut. The default D windows reappear in several analyses and are counted here just once. A and B appear separately in the original study.""")
    code("""extras=[protocol['groups'][g] for g in ('boardD-key1','boardD-key6','boardD-key15','boardD-repair','boardD-cut')]
assert all(g['verified']==g['encodes'] and g['over_1s_window']==0 for g in extras)
trials=counts['cases']+sum(v['trials'] for v in validation)+sum(g['verified'] for g in extras)
pictures=counts['encoded']+sum(v['pictures'] for v in validation)+sum(g['pictures'] for g in extras)
assert (trials,pictures)==(413,55551)
print(trials,'C and D hardware trials,',pictures,'coded pictures')
print('D recording and restoration',read('paired-D-trial-receipt.json')['sha256'],read('paired-D-rollback-receipt.json')['sha256'])
print('The original image was restored. Flash programming was disabled.')""")
    md("""## Original five-resolution A/B sweep

The following data come from the earlier A/B hardware study. A comparison of all tested rates follows the 30 fps tables. The first two tables pool the same 16 videos and exclude the camera. The third table uses separate live 90-input captures. The camera source is converted on the host to each requested raster. The FPGA does no scaling. B needs more than one PCIe transaction per picture at 540p and above. The C and D images support only 360p and 480p. The rest of this notebook retains the original C tests and the matched A/B subset for those two sizes.""")
    code("""allab=[p for p in read('ab-profiles.json') if p['group']=='board' and p['fps']==30]
abcam=[p for p in rows('ab-camera.csv') if p['group']=='board-live' and p['fps']=='30']
assert len(allab)==len(abcam)==10 and all(p['coded']==480 for p in allab)
table(allab,label+quality)
table(allab,label+latency)
for r in abcam:
    for k in ['actual_fps','kbps','p95_ms','delay_p95','held_vmaf','d50_vmaf','d50_ssim']:r[k]=float(r[k])
table(abcam,label+[('coded','Coded / 90'),('encode_skips','Skips'),('gaps','Gap IDs'),('actual_fps','Live fps'),('kbps','kb/s'),('p95_ms','Ready p95'),('delay_p95','Arrival p95'),('d50_late','Late 50'),('held_vmaf','VMAF'),('d50_vmaf','50 ms VMAF'),('d50_ssim','50 ms SSIM')])
table([p for p in read('ab-profiles.json') if p['group']=='board' and p['fps']!=30],label+[('kbps','kb/s'),('held_vmaf','Held VMAF'),('d50_vmaf','50 ms VMAF'),('delay_p95','Arrival p95 ms'),('d50_late','Late 50'),('d50_fresh','Fresh / 480')])
picture('ab-architecture.png')
picture('ab-fpga-delivery.png')""")
