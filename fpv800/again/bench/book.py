"""Build a reproducible executed notebook and a self-contained reading copy."""
from pathlib import Path
import os,sys,json,re,nbformat as nb
from nbclient import NotebookClient
from nbconvert import HTMLExporter
D=Path(__file__).resolve().parents[1]/'results'
os.chdir(D)
cells=[]
def md(s):cells.append(nb.v4.new_markdown_cell(s.strip()))
def run(s):cells.append(nb.v4.new_code_cell(s.strip()))
md("""# AV1 at 800 kb/s · More detail and less delay

**Two physical CertusPro-NX designs · Native 854 × 480 I420 · 30 frames per second**

The board runs one SRAM image at a time. Design A stores the previous reconstructed picture on chip. Design B uses two LPDDR4 slots with readback verification. The experiment changes the transport and how the encoder budgets bits within a picture. It also tests a separate receiver treatment on the emitted AV1 data.""")
md(Path('decision.md').read_text())
run('''from pathlib import Path
from IPython.display import HTML, Image, display
import html,hashlib,statistics as st,json,math
def read(name): return json.loads(Path(name+'.json').read_text())
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def picture(path): display(Image(filename=path,width=1160))
def table(labels,rows):
    def show(x):
        if x is None:return '—'
        if type(x)==float:return f'{x:,.4f}'
        if type(x)==int:return f'{x:,}'
        return html.escape(str(x))
    def row(vals,h=False):
        cell='th' if h else 'td'
        assert len(vals)==len(labels.split('|'))
        style="padding:9px 11px;white-space:nowrap;"+("color:white;background:#14314b;" if h else "")
        return '<tr>'+''.join(f'<{cell} style="{style}">{show(x)}</{cell}>' for x in vals)+'</tr>'
    display(HTML('<div style="overflow-x:auto"><table>'+row(labels.split('|'),True)+''.join(row(r) for r in rows)+'</table></div>'))
def label(r):return r['arch']+' · '+r['entry'].title()
def pct(a,b):return f'{a:,} / {b:,}   ({100*a/b:.1f}%)' if b else '—'
import csv
def rows(name):return list(csv.DictReader(Path(name+'.csv').open()))
def family(a):return {'F':'On-chip','H':'LPDDR4'}[a]
runs=('base','final')
summary={s:read(s+'_summary') for s in runs}
clips={s:read(s+'_scenes') for s in runs}
def choose(s,scope,a):return next(r for r in summary[s] if r['scope']==scope and r['arch']==a)
def series(scope):
    for a in 'FH':
        for s in runs:yield family(a)+(' • baseline' if s=='base' else ' • revised'),choose(s,scope,a)
for s in runs:
    receipts=read(s+'_sessions')
    for r in receipts:
        d=Path('..')/r['file']
        assert sha(d/'verified.json')==r['receipts']
        for f,h in json.loads((d/'verified.json').read_text()).items():assert sha(d/f)==h
        assert not (d/'stream.obu').exists() and not (d/'live.i420').exists()
        folder=(Path('../logs') if s=='final' else Path('../../next/logs'))/r['session']
        for tag in ('trial','rollback'):
            evidence=json.loads((folder/(tag+'-receipt.json')).read_text())
            assert evidence['load_verified'] and evidence['exit']==0 and not evidence['flash_programmed']
    for a in 'FH':
        for focus in ('full','holdout'):
            cs=[r for r in clips[s] if r['scope']==focus and r['arch']==a]
            assert [r['scene'] for r in cs]==[f'{i:02}' for i in range(1,17)]
            for category,source in [('flight',cs[:2]),('suite',cs)]:
                z=choose(s,focus+'_'+category,a)
                for field in ('held_vmaf','held_neg','held_ssim','d50_vmaf','d50_neg','d50_ssim'):
                    assert math.isclose(z[field],st.mean(r[field] for r in source))
        m=choose(s,'full_suite',a)
        assert m['packets']==14850 and m['checks_30']==14386
        assert m['peak_payload_second']<=100000 and m['peak_completed_second']<=100000
        assert m['fail_30']==m['encode_skips']==m['decoder_drops']==0
        assert (m['keys'],m['cuts'],m['inter'])==(184,31,14666)
        assert m['pace']=='30 Hz' and m['guarded']
filtered={}
signatures={}
for s in runs:
    for r in read(s+'_sessions'):
        if r['scene']=='cam':continue
        k=r['scene']
        meta=json.loads((Path('..')/r['file']/'audit.json').read_text())
        stamp=(r['source_sha256'],r['input_sha256'],meta['keys'],meta['cuts'])
        assert signatures.setdefault(k,stamp)==stamp
        assert filtered.setdefault((s,k),r['filtered_sha256'])==r['filtered_sha256']
print('Verified 16 matched sources, native input hashes, playback counts, score tables and volatile programming receipts.')
''')
md("""## 1 · What changed in flight?

The primary score gives each flight equal weight. All 16 clips reserved frame 540 through the end for this comparison. Both flights had training prefixes. Their reserved sections are a check for repeated tuning on familiar footage. These are two flights, so generalization to other locations, light levels and pilots remains uncertain.

All scores use the original unfiltered 1080p30 source on the presentation clock. Each native input is prepared on the host. At the receiver the 854 × 480 picture is cropped from its coded padding and scaled to 1080p for measurement. Every display tick selects the newest picture delivered by the deadline. Early blanks score zero. VMAF NEG suppresses enhancement gain, and SSIM measures structural similarity. Higher values are better.""")
run("""for scope in ('holdout_flight','holdout_suite','full_flight','full_suite'):
    print(scope.replace('_',' ').title())
    table('Hardware|Ticks|VMAF|VMAF 50 ms|NEG 50 ms|SSIM 50 ms|Late in sample',
        [[n,r['scored_frames'],r['held_vmaf'],r['d50_vmaf'],r['d50_neg'],r['d50_ssim'],r['late_scored']] for n,r in series(scope)])
picture('changes.png')""")
md("""## 2 · Per-clip results

The two charts share the same spoke order and radial scale for each metric. The table below reports the revised results at 50 ms. Each row covers only the reserved part of its source.""")
run("""for a in 'FH':picture('radar-'+a+'.png')
grid=[]
for f,h in zip(*[[r for r in clips['final'] if r['scope']=='holdout' and r['arch']==a] for a in 'FH']):
    assert f['scene']==h['scene']
    grid.append([f['scene'],f['name'],f['d50_vmaf'],h['d50_vmaf'],f['d50_neg'],h['d50_neg'],f['d50_ssim'],h['d50_ssim']])
table('ID|Source|On-chip VMAF|LPDDR4 VMAF|On-chip NEG|LPDDR4 NEG|On-chip SSIM|LPDDR4 SSIM',grid)""")
md("""### How consistent was the gain?

Each comparison pairs the same 16 reserved sections. The interval uses 20,000 resamples of whole videos with replacement, keeping the two scores together. This describes variation across this collection. Only two clips show flight, so no interval is inferred for pilots.""")
run("""import random
def vector(s,a):
    return [r['d50_vmaf'] for r in clips[s] if r['scope']=='holdout' and r['arch']==a]
def paired(title,old,new):
    rng=random.Random(800)
    v=[x-y for x,y in zip(new,old)]
    assert len(v)==16
    sample=sorted(sum(rng.choices(v,k=16))/16 for i in range(20000))
    return [title,st.mean(v),st.median(v),sum(x>0 for x in v),sum(x<0 for x in v),sample[499],sample[19499]]
table('Change in VMAF 50 ms|Mean|Median|Gains|Losses|2.5%|97.5%',
    [paired(family(a)+' revised minus baseline',vector('base',a),vector('final',a)) for a in 'FH']+
    [paired('Revised LPDDR4 minus on-chip',vector('final','F'),vector('final','H'))])""")
md("""## 3 · Tracking and recognition

Ten eleven-picture windows per recording test feature survival after ten frame intervals. YOLOX detections and OCR words use the first tick of each window. The reference is the same detector or OCR engine operating on the source. These counts estimate preservation of source results. A dash means there was no source target. The chroma column is mean absolute error against unfiltered native U and V samples in 8-bit values.""")
run("""for scope in ('holdout_flight','holdout_suite','full_suite'):
    print(scope.replace('_',' ').title())
    table('Hardware|Windows|Surviving tracks|Source detections|Source words|Chroma MAE',
        [[n,r['track_windows'],pct(r['track_match'],r['track_ref']),pct(r['object_match'],r['object_ref']),pct(r['word_match'],r['word_ref']),r['uv_mae']] for n,r in series(scope)])""")
md("""## 4 · Rate, latency and drops

Paced playback supplies one picture every 33⅓ ms. Each FPGA transaction includes one native frame. Measured DMA, host processing and timestamped admission to the output queue are separate from modeled delivery. The ideal FIFO transmits 100 AV1 bytes per millisecond, in order. No sensor exposure, RF framing, packet loss, receiver decode or display scanout is included. The extra 5 ms column counts packets that would be late with 5 ms more delay.

Both main runs use the same sender. It releases the bytes that fit immediately and then releases the remainder. The rate controller charges the whole packet for a second after its last byte is admitted. We check both the actual fragments and complete packet sizes in sliding wall-clock seconds, plus every 30 consecutive AV1 pictures. AV1 headers count toward the 800,000 bit/s limit. The measured times are queue admission times on the host. The queue starts empty for each recording.""")
run("""for scope in ('full_flight','full_suite'):
    print(scope.replace('_',' ').title())
    table('Hardware|Pictures|kb/s|Peak 30 B|Peak 1 s B|Max packet B|FPS|Skipped|Decoder drops',
        [[n,r['packets'],r['kbps'],r['max_rolling_bytes'],r['peak_payload_second'],r['peak_bytes'],r['receipt_fps'],r['encode_skips'],r['decoder_drops']] for n,r in series(scope)])
    table('Hardware|DMA p95 ms|Ready p95 ms|Delivery p95 ms|Late 50 ms|Late 67 ms|Late with +5 ms|Splits',
        [[n,r['dma_p95'],r['service_p95'],r['delay_p95'],r['late'],r['late67'],r['after5'],r['split_count']] for n,r in series(scope)])
table('Hardware|Keyframes|Cut triggers|Inter pictures|Reference MB/s|AXI MB/s',
    [[n,r['keys'],r['cuts'],r['inter'],r['logical_MBps'],r['axi_MBps']] for n,r in series('full_suite')])
picture('delay.png')""")
md("""The first picture, a detected cut or an interval of 90 pictures triggers a keyframe. There is no future-frame dependency. A damaged reference can persist for about three seconds without an earlier refresh. Reference MB/s counts the reconstructed payload used for reading and writing. LPDDR4 AXI data beats also include the verification readback. FPGA internal physical port traffic and DRAM bus overhead are outside these figures.

Both runs used the same pacing and rate limiter. Host load, PCIe service and encoded frame sizes may differ across individual replays. On matching input, packet lengths can diverge at a keyframe when input timing changes. The decoded picture and hardware reference checks are verified independently for each image. End-to-end glass-to-glass timing remains unmeasured.""")
md("""### If 800 kb/s also has to carry the radio protocol

The [capacity sweep](capacity.csv) replays the two recorded admission times for split packets and the single admission for ordinary packets. The sender and encoded sizes stay fixed. Each recording starts with an empty FIFO. The 800 kb/s case reproduces every recorded delay. Reducing the available payload rate represents a share of the link reserved for other traffic. A sustained deficit makes the queue grow even if the mean over all 16 recordings fits. These are deterministic sensitivity tests without radio measurements, retransmissions or feedback to the encoder.""")
run("""net=rows('capacity')
for scope in ('flight','suite'):
    print('Complete '+scope)
    table('Net AV1 kb/s|Reserved %|On-chip p95 ms|LPDDR4 p95 ms|On-chip late|LPDDR4 late|On-chip late +5 ms|LPDDR4 late +5 ms',
        [[int(f['net_kbps']),float(f['reserved_percent']),float(f['delay_p95_ms']),float(h['delay_p95_ms']),
          int(f['late_50']),int(h['late_50']),int(f['late_plus5']),int(h['late_plus5'])]
            for f,h in zip(*[[r for r in net if r['scope']==scope and r['arch']==a] for a in 'FH'],strict=True)])""")
md("""## 5 · What a receiver can add

These replays use the same FPGA bitstreams as the revised runs. The receiver either copies each picture or smooths 16 × 16 luma seams and 8 × 8 chroma seams, then applies a capped 3 × 3 luma contrast adjustment. The display filter uses AVX-512 on this host. Each path adds its own measured processing time and waits for the preceding picture to finish. Neither path changes encoded bytes or the FPGA reference. Results include held pictures at 50 ms. The latency and late columns here cover exactly the labeled frames.""")
run("""receivers=read('final_receiver')
for scope in ('holdout_flight','holdout_suite','full_flight','full_suite'):
    print(scope.replace('_',' ').title())
    subset=[r for r in receivers if r['scope']==scope]
    table('Store|Stage|VMAF|NEG|SSIM|Stage p95 ms|Delivery p95 ms|Late|Late at +5 ms',
        [[family(r['arch']),r['process'],r['d50_vmaf'],r['d50_neg'],r['d50_ssim'],r['receiver_p95'],r['delay_p95'],r['late'],r['after5']] for r in subset])
    table('Store|Stage|Tracks|Detections|Words',[[family(r['arch']),r['process'],pct(r['track_match'],r['track_ref']),pct(r['object_match'],r['object_ref']),pct(r['word_match'],r['word_ref'])] for r in subset])""")
md("""## 6 · FPGA implementation

All programmed candidates passed setup at 100 °C and −40 °C, hold at −40 °C, routing and DRC at the original clock targets. The host applies the selected native luma filter before supplying native pictures to the board. The FPGA selects among nine integer-pixel motion candidates and retains the exact previous reconstruction. No reference pixels cross PCIe. Both dav1d and libaom were used to verify the decoded pictures and the recorded hardware checks over the 896 × 512 padded references.""")
run("""picture('architecture.png')
devices=[(s,r) for s in runs for r in read(s+'_hardware')]
for s,r in devices:
    assert sha(Path('../..')/r['route']/'routed.bit')==r['bitstream']
    assert sha(Path('../..')/r['route']/'routed.twr')==r['report']
table('Run|LUT4|FF|EBR|LRAM|18×18|Hot setup ns|Cold setup ns|Hold ns',
     [[r['route'],r['LUT4'],r['FF'],r['EBR'],r['LRAM'],r['MULT18'],r['setup_hot_ns'],r['setup_cold_ns'],r['hold_cold_ns']] for s,r in devices])
table('Architecture|Route|Status|Hot ns|Cold ns|Hold ns',[[family(r['arch']),r['run'],r['status'],r.get('setup_hot_ns'),r.get('setup_cold_ns'),r.get('hold_cold_ns')] for r in read('routes')])""")
md("""### Timing margins

The on-chip image uses placement 1 of the revised F map. The LPDDR4 image uses placement 7 of the H map with an independent output-ready signal and a second register sampling the same abort command. Its first route missed hot setup by 0.016 ns. Rerouting with grade 8 for setup optimization preserved the placement and the full final timing constraint section. Qualification used the board's original grade 9 targets at 100 °C and −40 °C, plus the fast hold corner. That LPDDR4 result has only 0.003 ns hold margin. The later credit-register experiment was excluded from the deployed pair.

The on-chip test overlapped other routing jobs. The last LPDDR4 capture ran after those jobs ended. Capture used cores 6 and 7 throughout. The separate runs do not isolate a small intrinsic latency difference between memory types.""")
run("""lineage=read('route_lineage')
assert lineage['ready7']['constraints']==lineage['readyp7']['constraints']
assert lineage['ready7']['map']==lineage['readyp7']['map']
assert lineage['readyp7']['timing_errors']==[0,0,0]
assert len(set(r['bitstream'] for r in read('final_hardware')))==2
print('Verified independent images and reroute provenance.')""")
md("""### Comparing the encoded pictures

The two runs on the same board used matching input hashes and identical keyframe positions. Different timings within the encoder can still change its decisions. The [paired audit](matched.csv) compares the recorded 128-bit reconstruction checks after every picture. A new inter difference counts only if both encoders began with a matching previous reconstruction. A previous [Verilator replay](../../next/terra/repeat/README.md) reproduced two different keyframe outcomes by delaying an input word by one clock. The current hardware traces do not resolve individual word timing.""")
run("""matches=rows('matched')
def count(field):return sum(int(r[field]) for r in matches)
assert count('pictures')==14850 and count('keys')==184
table('Pictures|Keys|Keys with different checks|New inter differences|Different packet lengths|Identical files',
      [[count('pictures'),count('keys'),count('different_keys'),count('inter_mismatch_after_equal_last'),
        count('different_lengths'),sum(r['same_OBU']=='True' for r in matches)]])
loads=rows('receipts')
assert len(loads)==10 and sum(int(r['frames']) for r in loads)==80550
table('Experiment|Image|Streams|Pictures|Keys|AV1 bytes|Removed streams',
      [[r['experiment'],r['route'],int(r['streams']),int(r['frames']),int(r['keys']),int(r['total_av1_bytes']),int(r['removed_streams'])] for r in loads])""")
md("""### Where the time and bits went

The previous input transfer carried 3,133,440 bytes. The revision sends 1,792 interleaved records of 640 bytes plus a 4,096-byte guard page. Each result retains its 524,288-byte checked envelope. Only the AV1 bytes enter the link model. The nominal PCIe rates below count payload bytes at 30 Hz and exclude protocol overhead.

Of 1,792 blocks, 640 lie in the center, 980 have visible content outside it and 172 are entirely outside the crop. The earlier encoder allocated the same nominal increment to outer blocks and blocks wholly outside the visible picture. The revised design leaves the partially visible right column eligible for residuals, suppresses residuals in fully padded blocks and shifts more of the budget to the center. These nominal targets influence rate pressure. Actual allocation follows the coded content.""")
run("""table('Run|Input B|In MB/s|Out MB/s|Total MB/s',
      [[name,n,n*30/1e6,524288*30/1e6,(n+524288)*30/1e6] for name,n in [('Previous',3133440),('Revised',1792*640+4096)]])
table('Run|Center target B|Outer target B|Padding target B|Total B',
   [[name,640*c/4096,980*x/4096,172*p/4096,(640*c+980*x+172*p)/4096] for name,c,x,p in [('Previous',9216,6023,6023),('Revised',12288,4894,1024)]])""")
md("""## 7 · How we chose the settings

Short screens use 270 frames on each flight and 90 frames on each other source. Both screens ran on the previous physical images. Price controls the penalty for motion information. The filter screen tests the original native conditioner, motion attenuation, a local edge adjustment and wider sharpening. The undershoot alternative changes the allocation mode using past packet sizes.""")
run("""def variant(x):
    return {'g001c5q15':'Original', 'g001c5q15m':'Motion','g001c5q15e':'Edges','g001c5q15w':'Wider','g001c5q15r':'Undershoot'}[x]
for stem in ('price','filter'):
    v=read(stem+'_summary')
    def shortname(x):return 'Price '+x[5] if stem=='price' else variant(x)
    table('Store|Trial|Flight VMAF|Flight NEG|Flight SSIM|Suite VMAF|Suite SSIM|Flight p95 ms|Suite late',
      [[family(x['arch']),shortname(x['entry']),x['d50_vmaf'],x['d50_neg'],x['d50_ssim'],y['d50_vmaf'],y['d50_ssim'],x['delay_p95'],y['late']] for x,y in zip(v[::2],v[1::2])])""")
md("""### Host optimization on the previous images

The edge filter was vectorized after the first pass. All 32 submitted clip hashes matched the scalar version. In each run, elapsed processing time includes the gain calculation. The two replays ran at different times on a shared host, so their queueing delays can also change. The main comparison uses the vectorized implementation.""")
run("""original=read('filter_sessions')
for r in read('vector_sessions'):
    ref,=[z for z in original if (z['arch'],z['entry'],z['scene'])==(r['arch'],r['entry'],r['scene'])]
    assert ref['input_sha256']==r['input_sha256'] and ref['filtered_sha256']==r['filtered_sha256']
table('Store|Method|Filter p95 ms|Delivery p95 ms|Late of 1,800|VMAF at 50 ms',
    [[family(r['arch']),name,r['prep_p95'],r['delay_p95'],r['late'],r['d50_vmaf']] for name,stem in [('Scalar','filter'),('AVX2','vector')] for r in read(stem+'_summary') if r['scope']=='screen_suite' and r['entry']=='g001c5q15e'])""")
md("""### Separating the shorter transfer from picture allocation

The first pair of rows per sample uses the same edge filter, with the full and shortened input transfers on the LPDDR4 design. The last table tracks each change over complete flight clips. The tests were paced on the same board in separate sessions. The change in DMA time is measured. Delivery includes the ideal link model. The final comparison adds visible-picture allocation while keeping the shorter transfer and the filter.""")
run("""table('Sample|Transport|Pictures|DMA p95 ms|Delivery p95 ms|Late 50 ms|VMAF 50 ms',
      [[scope,kind,r['packets'],r['dma_p95'],r['delay_p95'],r['late'],r['d50_vmaf']]
        for scope in ['flight','suite'] for stem,kind in [('vector','Previous'),('shortH','Short')]
        for r in read(stem+'_summary') if r['arch']=='H' and r['scope']=='screen_'+scope and r['entry']=='g001c5q15e'])
table('LPDDR4 full flights|kb/s|DMA p95 ms|Delivery p95 ms|Late|VMAF|NEG|SSIM',
      [[kind,r['kbps'],r['dma_p95'],r['delay_p95'],r['late'],r['d50_vmaf'],r['d50_neg'],r['d50_ssim']]
          for stem,kind in [('base','Previous'),('transit','Edge + short'),('final','Edge + short + allocation')]
          for r in read(stem+'_summary') if r['arch']=='H' and r['scope']=='full_flight'])""")
md("""### Simulation checks

Astra verified transfer counts under stalled and reordered completions and checked rejection of bad padding and damaged references. Sol compared allocation modes on identical native inputs. Terra tested an in-loop CDEF proposal using reconstructed picture feedback and independent decoders. These results establish behavior on short simulation samples. The physical FPGA results above exclude encoder-side CDEF.""")
run("""sim=rows('../terra/results/summary')
table('Flight|Simulation|VMAF|NEG|SSIM|kb/s',
      [[r['scene'],r['test'],float(r['d50_vmaf']),float(r['d50_neg']),float(r['d50_ssim']),float(r['bps'])/1000] for r in sim if r['test'] in ('base','in_loop_ideal')])""")
md("""## 8 · Why 480p30?

The earlier physical size screen covered the first 30 source ticks of all 16 files at each resolution. This table gives historical context only. The all-key path has no reference. The LPDDR4 K path uses a same-position predictor. F and H in that earlier screen used nine positions with older motion and allocation settings. The on-chip J build tested same-position prediction at 540p. The new motion and allocation policy was tested at 480p30 only. The earlier [size study](../../E/results/decision.md) and [cadence study](../../reports/profiles.csv) include different sampling and pacing.

The short tests gave little reason to prefer 720p or 1080p for flight. Dropping to 15 fps doubles the time between fresh pictures to 66.7 ms. The full-file study here keeps 30 fps to preserve piloting response.""")
run("""earlier=rows('../../E/results/profiles')
types={'A':'All-key','K':'LPDDR4 • center','J':'Internal • center','H':'LPDDR4 • motion','F':'Internal • motion'}
past=[r for r in earlier if r['group'] in ('board','boardK','boardJ','boardF','boardH') and r['arch'] in types and int(r['fps'])==30]
assert all(int(r['frames'])==480 for r in past)
table('Historical encoder|Height|kb/s|VMAF 50 ms|Flight VMAF 50 ms|Late out of 480',
    [[types[r['arch']],int(r['height']),float(r['kbps']),float(r['d50_vmaf']),float(r['pov_d50']),int(r['d50_late'])] for r in sorted(past,key=lambda r:(int(r['height']),r['arch']))])
cadence=[r for r in rows('../../reports/profiles') if r['group']=='board' and r['arch']=='A' and r['height']=='480']
table('Historical all-key 480p|Picture interval ms|kb/s|VMAF 50 ms|SSIM 50 ms',
    [[r['fps']+' fps',1000/int(r['fps']),float(r['kbps']),float(r['d50_vmaf']),float(r['d50_ssim'])] for r in cadence])""")
md("""## 9 · Camera coverage

The CrossLinkU camera was absent during this round. The table shows the previous images on two different live captures and serves only as historical context. A 1920 × 1080 YUYV source was converted to the encoder input size on the host. Gaps count missing camera sequence numbers. These tests cannot establish camera latency for the new bitstreams.""")
run("""table('Previous camera run|Frames|Camera gaps|Skips|Drops|FPS|kb/s|VMAF 50 ms|SSIM 50 ms|Delivery p95 ms',
      [[family(r['arch']),r['packets'],r['camera_gaps'],r['encode_skips'],r['decoder_drops'],r['receipt_fps'],r['kbps'],r['d50_vmaf'],r['d50_ssim'],r['delay_p95']] for r in read('previous_camera')])""")
md("""## Evidence

[Interactive comparison](radar.html) · [Complete results](final_summary.csv) · [All clips](final_scenes.csv) · [Previous hardware](base_summary.csv) · [Receiver](final_receiver.csv) · [Hardware](final_hardware.csv) · [Route attempts](routes.csv) · [Sessions](final_sessions.csv) · [Programming receipts](receipts.csv) · [Previous live captures](previous_camera.csv) · [Price sweep](price_summary.csv) · [Filter sweep](filter_summary.csv) · [Latency sensitivity](delay.csv)

The executed report uses compact measurements. The per-frame checks and programming receipts are retained in the workspace. Re-decoding the hardware output requires a new run. This round retains no raw or compressed test footage.""")
doc=nb.v4.new_notebook(cells=cells)
doc.metadata.kernelspec=dict(name='scu200-camera',display_name='Python (SCU200 Camera)',language='python')
NotebookClient(doc,kernel_name='scu200-camera',timeout=180).execute()
assert all(c.execution_count and not any(o.output_type=='error' for o in c.outputs) for c in doc.cells if c.cell_type=='code')
nb.write(doc,'CertusPro-800.executed.ipynb')
exporter=HTMLExporter(template_name='lab',exclude_input=True,exclude_input_prompt=True,exclude_output_prompt=True)
exporter.mathjax_url='';exporter.require_js_url='';exporter.jquery_url=''
body,_=exporter.from_notebook_node(doc)
body=re.sub(r'<script\b[^>]*>.*?</script\s*>','',body,flags=re.S|re.I)
body=re.sub(r'<a href="\.\./[^"]*">(.*?)</a>',r'\1',body,flags=re.S)
body=body.replace('<title>Notebook</title>','<title>Transcodium AV1 • Hardware qualification at 800 kb/s</title>')
body=body.replace('</head>','''<style>
body.jp-Notebook{max-width:1300px;margin:auto;padding:14px 20px 64px}
body .jp-RenderedHTMLCommon{line-height:1.6}body .jp-RenderedHTMLCommon p{max-width:102ch}
body .jp-RenderedHTMLCommon h2{border-top:1px solid #bad1dc;padding-top:24px}
body img{border-radius:10px}body .jp-RenderedHTMLCommon th{color:#fff!important;background:#14314b!important;padding:9px 11px}
body .jp-RenderedHTMLCommon h1{font-size:2.45em;letter-spacing:-.035em;font-weight:650}
body .jp-RenderedHTMLCommon a{color:#00736d}</style></head>''')
Path('report.html').write_text(body)
print('PASS',sum(c.cell_type=='code' for c in doc.cells),'executed cells')
