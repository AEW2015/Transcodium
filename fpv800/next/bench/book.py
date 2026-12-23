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
md("""# AV1 for piloting at 800 kb/s
**Lattice CertusPro-NX • 854 × 480 native I420 input • 30 fps • Physical FPGA**

Both encoders use the same filter and one previous reconstructed picture. The on-chip build stores it inside the FPGA. The LPDDR4 build alternates two external slots. Sol priced motion vectors, Astra tuned the block bit budget, and Terra tested additional motion positions and filtering. These tests used one physical board with different volatile images.""")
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
        folder=Path('../logs')/r['session']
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
signatures={}
for s in runs:
    for r in read(s+'_sessions'):
        if r['scene']=='cam':continue
        k=r['scene']
        meta=json.loads((Path('..')/r['file']/'audit.json').read_text())
        stamp=(r['source_sha256'],r['input_sha256'],r['filtered_sha256'],meta['keys'],meta['cuts'])
        assert signatures.setdefault(k,stamp)==stamp
print('Verified 16 matched sources, native and filtered hashes, playback counts, score tables and volatile programming receipts.')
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

### Host load and release timing

The main baseline runs (equalF and equalH) and revised runs (pilotF and pilotH) pinned capture to cores 6 and 7. We kept our concurrent routing and scoring jobs off those cores. Other system load varied. Earlier tests shared host cores with other work. The guard runs and finalH released whole packets. The splitH run used fragments. The F suffix identifies the internal memory path and H identifies LPDDR4.

The replay columns hold packet sizes and recorded timestamps fixed. They estimate how many frames would be late if the link waited for the complete packet or started sending a prefix early. Differences across separate trials can also reflect system scheduling and changes in encoded pictures. The raw peak is computed at packet creation. The limiter controls admission to the link.""")
run("""table('Experiment|Frames|Raw B/s peak|Limited B/s peak|Whole replay late|Split replay late|Observed late',
    [[r['experiment'],r['pictures'],r['raw_peak'],r['cap_peak'],r['one_late'],r['fragment_late'],r['observed_late']] for r in read('release') if r['scope']=='suite'])
prior=read('unguarded_summary')
table('Initial unguarded run|30-frame peak B|Wall peak B|Late',[[family(r['arch']),r['max_rolling_bytes'],r['peak_completed_second'],r['late']] for r in prior if r['scope']=='full_suite'])""")
md("""### Repeatability of the picture stream

Each pair used the same FPGA image, input pixels, filter, frame IDs, quantizer and key positions. A changed key means the 128-bit hardware check of the reconstructed picture differed between sessions. An inter start is a mismatch immediately following equal references. Each stream separately passed both decoder checks. The two VMAF columns give the second run minus the first, before and after considering deadlines.

Terra’s [controlled simulation](../terra/repeat/README.md) showed how this can happen. Delaying a single input word by 12 ns on clip 04 changed the emitted-byte count by one when block 1,717 sampled it. This changed how many luma terms the encoder kept. The two simulations reproduced both physical runs’ packet lengths and reference checks across the key and two following pictures. A phase sweep reproduced 13 of the 16 opening keys in each run. The hardware did not record per-word timing, so the exact physical trigger remains unknown.""")
run("""table('First|Second|Sizes changed|Mean abs Δ bytes|Keys changed|Same prior|Inter starts|Δ VMAF|Δ VMAF 50 ms',
    [[r['first'],r['second'],r['length_changes'],r['abs_bytes'],pct(r['key_changes'],r['keys']),r['inter_same_prior'],r['inter_starts'],r['delta_held'],r['delta_d50']] for r in read('repeat')])""")
md("""## 5 · Live CrossLinkU camera

The camera negotiated 1920 × 1080 YUYV. The host performed area conversion to the native encoder input. Live trials are different captures. Scene content and reference targets change, so direct ranking uses the matched flight files. Capture gaps count missing camera sequence numbers before the encoder. Live delivery uses the recorded camera dequeue times. No live packet needed splitting. Task measurements use the midpoint window.""")
run("""live=read('final_camera')
history=read('wholeH_camera')
samples=[('LPDDR4 • first',history[0])]+[(family(r['arch'])+' • repeat' if r['arch']=='H' else family(r['arch']),r) for r in live]
table('Run|Received|Camera gaps|Encoder skips|Decoder drops|Keys|kb/s|FPS|Ready p95|FIFO p95|Late',
    [[n,r['packets']+r['encode_skips'],r['camera_gaps'],r['encode_skips'],r['decoder_drops'],r['keys'],r['kbps'],r['receipt_fps'],r['service_p95'],r['delay_p95'],r['late']] for n,r in samples])
table('Run|VMAF 50 ms|NEG 50 ms|SSIM 50 ms|Tracks|Detections|Words',
    [[n,r['d50_vmaf'],r['d50_neg'],r['d50_ssim'],pct(r['track_match'],r['track_ref']),pct(r['object_match'],r['object_ref']),pct(r['word_match'],r['word_ref'])] for n,r in samples])""")
md("""## 6 · FPGA implementation

All programmed candidates passed setup at 100 °C and −40 °C, hold at −40 °C, routing and DRC at the original clock targets. The host applies the fixed Sol 7 × 7 luma filter before supplying native pictures to the board. The FPGA selects among nine integer-pixel motion candidates and retains the exact previous reconstruction. No reference pixels cross PCIe. Both dav1d and libaom were used to verify the decoded pictures and the recorded hardware checks over the 896 × 512 padded references.""")
run("""picture('architecture.png')
devices=[(s,r) for s in runs for r in read(s+'_hardware')]
for s,r in devices:
    assert sha(Path('../..')/r['route']/'routed.bit')==r['bitstream']
    assert sha(Path('../..')/r['route']/'routed.twr')==r['report']
table('Run|LUT4|FF|EBR|LRAM|18×18|Hot setup ns|Cold setup ns|Hold ns',
     [[r['route'],r['LUT4'],r['FF'],r['EBR'],r['LRAM'],r['MULT18'],r['setup_hot_ns'],r['setup_cold_ns'],r['hold_cold_ns']] for s,r in devices])
table('Architecture|Route|Status|Hot ns|Cold ns|Hold ns',[[family(r['arch']),r['run'],r['status'],r.get('setup_hot_ns'),r.get('setup_cold_ns'),r.get('hold_cold_ns')] for r in read('routes')])""")
md("""## 7 · Why these changes were selected

The first screen used the original routed hardware on 270 pictures of each flight and 90 from each other clip. A PCIe link check interrupted the first on-chip pass on clip 8. All of clip 8 and the remaining clips were repeated. Motion codes 133 and 137 apply rate-dependent gain pressure to 5 and 9. This screen ran at hardware throughput and used a simulated presentation clock.

The second table isolates the new RTL in simulation on the first 90 frames of each flight. The gain code is 1, the motion price is 5 and the allocation code is 15. These settings favor inexpensive inherited vectors, preserve coherent edges, suppress small residuals and shift a limited budget toward the middle of the picture. The mode with the highest VMAF reduced SSIM on several clips, so structural quality and task counts are reported separately.""")
run("""table('Hardware|Code|Flight VMAF 50 ms|NEG 50 ms|SSIM 50 ms|kb/s',
    [[family(r['arch']),r['entry'],r['d50_vmaf'],r['d50_neg'],r['d50_ssim'],r['kbps']] for r in read('pressure_summary') if r['scope']=='screen_flight'])
contrasts=rows('../sol/results/contrasts')
table('Flight simulation|Δ VMAF|Δ NEG|Δ SSIM|Δ kb/s',[[r['contrast'].replace('_',' '),float(r['vmaf']),float(r['neg']),float(r['float_ssim']),float(r['kbps'])] for r in contrasts if r['scope']=='flight'])
motion=rows('../sol/results/paired/a15g1c5-90/summary')
table('Simulation sample|Gain|Price|Allocation|VMAF|NEG|SSIM|New vectors % of moving|Peak 30 B',[[r['scene'],r['gain'],r['cost'],r['aq'],float(r['vmaf']),float(r['neg']),float(r['ssim']),r['new_pct_moving'],r['peak30']] for r in motion])""")
md("""A fixed outstanding-byte reserve lost 0.126 VMAF on the short simulation screen. The older-reference screen used a prediction-cost estimate, without a complete GOLDEN bitstream. A wider ±32 pixel horizontal search lost 0.146 VMAF and added about 0.61 ms in paired simulation. Terra’s finer ±2, ±4 and ±8 search gained 0.370 VMAF on the two 90-frame prefixes. Its hardware route failed hot setup at −2.292 ns. The separate CDEF kernel passed functional testing. Simulated filtering gained 0.66 VMAF with ideal timing, while two serialized filter cores missed 36 of 60 deadlines. The qualified encoders use LAST and the nine motion positions.

### Checking the allocation choice on the FPGA

Both F and H used the revised motion selector on exactly the same 270 and 90 picture prefixes as the first screen. The two allocation settings share inter DC suppression and the center budget. Code 15 also changes coefficient retention based on local contrast. These excerpts informed the design. The reserved frames reported in section 1 start later.""")
run("""table('Memory|Clips|Allocation|VMAF 50 ms|NEG 50 ms|SSIM 50 ms|kb/s|Late',
    [[family(r['arch']),r['scope'].split('_')[-1],int(r['entry'].split('q')[-1]),r['d50_vmaf'],r['d50_neg'],r['d50_ssim'],r['kbps'],r['late']] for r in read('balance_summary')])""")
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
md("""### Evidence

[Final measurements](final_summary.csv) · [Baseline](base_summary.csv) · [Per-clip results](final_scenes.csv) · [Camera](final_camera.csv) · [Hardware inventory](final_sessions.csv) · [Programming receipts](receipts.csv) · [Timing](routes.csv) · [Added delay](delay.csv) · [Release timing](release.csv) · [Repeatability](repeat.csv) · [Motion screen](pressure_summary.csv) · [Allocation screen](balance_summary.csv) · [Literature and design rationale](../../duel/VMAF_NEXT.md)

The numerical notebook reruns from compact measurements in this workspace. Generated camera, encoded and decoded footage was removed after verification. A fresh board run is required to reproduce pixel decoding from scratch.""")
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
body img{border-radius:10px}body .jp-RenderedHTMLCommon th{color:#fff!important}
body .jp-RenderedHTMLCommon h1{font-size:2.45em;letter-spacing:-.035em;font-weight:650}
body .jp-RenderedHTMLCommon a{color:#00736d}</style></head>''')
Path('report.html').write_text(body)
print('PASS',sum(c.cell_type=='code' for c in doc.cells),'executed cells')
