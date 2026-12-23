"""Build a reproducible executed notebook and a self-contained reading copy."""
from pathlib import Path
import os,sys,json,re,nbformat as nb
from nbclient import NotebookClient
from nbconvert import HTMLExporter
D=Path(__file__).resolve().parent/'results'
os.chdir(D)
cells=[]
def md(s):cells.append(nb.v4.new_markdown_cell(s.strip()))
def run(s):cells.append(nb.v4.new_code_cell(s.strip()))
md("""# Sol and Terra at 800 kb/s
**Transcodium AV1 · Lattice CertusPro-NX · Physical hardware · 854 × 480 at 30 fps**

Sol uses on-chip memory for the previous reconstructed picture. Terra uses the board’s LPDDR4. Astra advised both agents. Each proposed a host-side filter and motion settings for an existing FPGA image. We also swapped their settings and replayed the original unfiltered control on both images.""")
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
scenes,summary,live,events,devices,sessions,paired,windows=map(read,('scenes','summary','camera','cases','implementation','sessions','paired','windows'))
def subset(scope):
    return sorted([r for r in summary if r['scope']==scope],key=lambda r:(r['entry']!='control',r['entry'],r['arch']))
def contenders(rows):return [r for r in rows if (r['arch'],r['entry']) in [('F','sol'),('H','terra')]]
def quality(rows):
    table('Hardware · entry|Scored ticks|VMAF|VMAF 50 ms|NEG 50 ms|SSIM 50 ms|UV MAE|UV PSNR (dB)',
          [[label(r),r['scored_frames'],r['held_vmaf'],r['d50_vmaf'],r['d50_neg'],r['d50_ssim'],r['uv_mae'],r['uv_psnr']] for r in rows])
assert len(events)==98 and len(sessions)==2 and len(live)==2
assert sum(s['packets'] for s in sessions)==sum(e['packets'] for e in events)
assert all(r['packets']==14850 for r in subset('complete-suite'))
assert all(r['scored_frames']==11970 for r in subset('holdout-suite'))
assert all(r['scored_frames']==1890 for r in subset('holdout-flight'))
assert sum(g['verified'] for g in read('protocol')['groups'].values())==98 and not read('protocol')['issues']
for entry in ('sol','terra','control'):
    for i in range(1,17):
        rows=[e for e in events if e['scene']==f'{i:02}' and e['entry']==entry]
        assert len(rows)==2 and len({r['raw'] for r in rows})==len({r['submitted'] for r in rows})==1
for r in subset('holdout-suite'):
    selected=[c for c in scenes if c['scope']=='holdout' and label(r)==label(c)]
    assert len(selected)==16 and math.isclose(st.mean(v['d50_vmaf'] for v in selected),r['d50_vmaf'])
print(f"Verified {len(events)} physical cases and {sum(s['packets'] for s in sessions):,} AV1 packets.")''')
md("""## 01   Flight comparison
Bando and Freestyle Peak are the two flight recordings. Scores are calculated against the unmodified 1080p originals. The normal model and VMAF NEG respond differently to added sharpening. SSIM and the task checks help identify tradeoffs. The UV measurements compare decoded native chroma to the input before filtering and before any display delay. Smaller mean absolute error is better.

Rows labelled **F** use on-chip memory. **H** uses LPDDR4. Controls use the unfiltered picture and gain code 9. Each clip gets equal weight. The primary comparison excludes indices 0–89 and 405–494 in every recording. That removes the current tuning prefix and a previously used sample, while retaining continuous encoder and link state. This tests later time ranges of the same videos.""")
run("""picture('matrix.png')
quality(subset('holdout-flight'))""")
md("""## 02   All sixteen scenes
A direct contest compares each agent on its assigned hardware. The swapped runs isolate the effect of the reference memory at fixed settings. Paired differences below are after minus before. The interval is the central 95% of 20,000 paired resamples of the 16 clips. It describes variation in this suite. Two flight recordings are too few for a general claim about new flights.""")
run("""picture('radar.png')
quality(subset('holdout-suite'))
table('Before|After|Δ VMAF 50 ms|Low|High|Clips improved|Bando Δ|Peak Δ',[[r['before'],r['after'],r['delta'],r['lower'],r['upper'],r['positive'],r['flight01'],r['flight02']] for r in paired if r['scope']=='holdout' and r['metric']=='d50_vmaf'])""")
run("""def clip(scene,arch,p):
    return next(r for r in scenes if r['scene']==scene and r['arch']==arch and r['entry']==p and r['scope']=='holdout')
def by_scene(i):
    scene=f'{i:02}'
    a,b,f,h=[clip(scene,*x) for x in [('F','sol'),('H','terra'),('F','control'),('H','control')]]
    return [scene,a['title'],a['d50_vmaf'],b['d50_vmaf'],a['d50_neg'],b['d50_neg'],a['d50_ssim'],b['d50_ssim'],a['d50_vmaf']-f['d50_vmaf'],b['d50_vmaf']-h['d50_vmaf']]
table('ID|Video|Sol|Terra|Sol NEG|Terra NEG|Sol SSIM|Terra SSIM|Sol Δ VMAF|Terra Δ VMAF',[by_scene(i) for i in range(1,17)])""")
md("""The next two tables include every source tick, including the tuning segments. The first covers the two flight recordings, the second covers the complete suite. Source-aligned VMAF uses a decoded picture even if it arrives late. The deadline-aware columns replace late pictures with the most recent available picture, with a zero score for an empty display.""")
run("""quality(subset('complete-flight'))
quality(subset('complete-suite'))""")
md("""## 03   What can still be tracked and read?
Each 11-frame window tests whether features persist for ten steps. YOLOX detections and OCR words are sampled at its first tick. Ratios pool matches and source counts over the selected windows. A dash means there was no target in the source. The reference is what the same detector or OCR recognized in the original. It is a proxy for visibility with no hand-labeled ground truth. Each table uses only windows entirely within its time range.""")
run("""def tasks(rows):
    table('Hardware · entry|Windows|Tracks retained|Objects recalled|Detection precision|Words recovered',
        [[label(r),r['track_windows'],pct(r['track_match'],r['track_ref']),pct(r['object_match'],r['object_ref']),pct(r['object_match'],r['object_pred']),pct(r['word_match'],r['word_ref'])] for r in rows])
print('Flight clips, held-out windows')
tasks(subset('holdout-flight'))
print('All 16 videos, held-out windows')
tasks(subset('holdout-suite'))
print('All 16 videos, all 160 windows')
tasks(subset('complete-suite'))""")
md("""## 04   Payload and response time
All subsequent playback measurements cover complete recordings. The limit includes AV1 headers. The test checks each rolling 30-picture window against 100,000 bytes. An average picture budget of 3,333⅓ bytes is also reported. A byte takes 0.01 ms on the 800 kb/s link. Stored playback inputs arrive on a simulated 30 Hz clock. The hardware runs as fast as it accepts submissions. Packet-ready time includes host filtering, packing, PCIe, FPGA processing and packet assembly. The display model serializes complete packets in order, one at a time. The extra 5 ms column shows how many packets would arrive late with a further fixed delay.""")
run("""allruns=subset('complete-suite')
table('Hardware · entry|Avg kb/s|Max kb/s|Windows over|Largest bytes|Over 3,333 B|Keys|Cuts|Inter',[[label(r),r['kbps'],r['peak_30_kbps'],pct(r['fail_30'],r['checks_30']),r['peak_bytes'],r['over_picture'],r['keys'],r['cuts'],r['inter']] for r in allruns])
table('Hardware · entry|Unpaced fps|Filter p95 ms|Ready p95 ms|Arrival p95 ms|Late|Repeated|Decode drops|Late with +5 ms',
 [[label(r),r['receipt_fps'],r['prep_p95'],r['service_p95'],r['delay_p95'],r['late'],r['repeats'],r['decoder_drops'],r['after5']] for r in allruns])""")
md("""### Live CrossLinkU camera
The two 960-frame captures occurred at different times. Use them to check delivery and continuity. The source clock starts at USB dequeue. USB sequence gaps precede the encoder. The wall-clock limit uses actual completion timestamps. Neither the playback calculation nor the camera trial measures exposure-to-display latency.""")
run("""table('Hardware · entry|Packets|Output fps|USB gaps|Encode skips|Decode drops|Late|Ready p95 ms|Arrival p95 ms',
 [[label(r),r['packets'],r['encoded_fps'],r['source_gaps'],r['encode_skips'],r['decoder_drops'],r['late'],r['service_p95'],r['delay_p95']] for r in live])
table('Hardware · entry|Avg kb/s|Wall peak|Wall failures|30-picture peak|30-picture failures|Keys',
 [[label(r),r['kbps'],r['peak_kbps'],r['window_fail'],r['peak_30_kbps'],r['fail_30'],r['keys']] for r in live])
quality(live)
tasks(live)""")
md("""## 05   Physical implementation
Sol strengthens local detail with a 7 × 7 filter and uses gain 5. Terra limits the added detail with a 13 × 13 neighborhood, a smaller 3 × 3 neighborhood and recent changes in the image. It switches between gain 5 and 9. Both adjust the current native picture on the host with no lookahead and leave its chroma bytes untouched. The gains control motion acceptance. A smaller code accepts a smaller reduction in prediction error. Astra’s activity measure uses 6,254 samples of luma compared to their four neighbors.

The on-chip design reads the old reconstruction before replacing it and saves the rows needed for motion search. H alternates two LPDDR4 slots with a single previous reference. It reads back all writes before committing. The AXI column sums measured data beats for previous-reference reads, writes and verification reads at 30 Hz. It excludes bus protocol overhead. Neither design transfers reference pixels to the host. Timing slack is from the routed FPGA reports. Positive values passed the checked timing constraints.""")
run("""picture('architecture.png')
table('Image|LUT4|FF|EBR|LRAM|Setup hot ns|Setup cold ns|Hold cold ns|Timing violations',
[[r[k] for k in ('arch','LUT4','FF','EBR','LRAM','setup_hot_ns','setup_cold_ns','hold_cold_ns','violations')] for r in devices])
table('Hardware · entry|Reference MB/s|LPDDR4 AXI MB/s|Motion gain counts',[[label(r),r['logical_MBps'],r['axi_MBps'],r['gains']] for r in allruns])
h=[e for e in events if e['arch']=='H']
assert h[0]['first']==1 and all(a['last']+1==b['first'] for a,b in zip(h,h[1:]))
assert h[-1]['last']==sum(e['packets'] for e in h)
assert all(e['ddr_writes']==e['ddr_readback']==487424*e['packets'] for e in h)
print(f"Verified {h[-1]['last']:,} LPDDR4 commits. Both sessions returned to {sessions[0]['restored'][:16]}…")
table('Image|Physical cases|Packets|Image SHA-256 prefix|Restored SHA-256 prefix',[[r['arch'],r['cases'],r['packets'],r['image'][:16],r['restored'][:16]] for r in sessions])""")
md("""## 06   Results and retention
The report retains metrics, per-frame records, configuration hashes and diagrams. Video data was used for offline verification and then removed. This notebook reruns from the compact results. Recomputing image scores requires a new playback and capture.

### Evidence and limitations
The two routes were already closed and were loaded temporarily into SRAM. The agent changes are host code and motion controls. All recorded AV1 packets were decoded with dav1d and libaom. The checks cover the padded reconstructed reference and the displayed crop. Hardware reference checks are rolling 128-bit checks. They do not establish full physical memory isolation.

The fixed 480p30 comparison follows the previous multi-resolution piloting study. An acknowledged recovery request can trigger a key. With no feedback, a damaged reference may persist for up to three seconds at this interval. These results omit packet loss, air-interface overhead, receiver decode, display and exposure time. Actual flight use requires independent validation.

[Summary CSV](summary.csv) · [Per-scene CSV](scenes.csv) · [Matched window counts](windows.csv) · [Session evidence](cases.csv) · [Live results](camera.csv) · [Implementation and slack](implementation.csv)""")
doc=nb.v4.new_notebook(cells=cells)
doc.metadata.kernelspec=dict(name='scu200-camera',display_name='Python (SCU200 Camera)',language='python')
NotebookClient(doc,kernel_name='scu200-camera',timeout=180).execute()
assert all(c.execution_count and not any(o.output_type=='error' for o in c.outputs) for c in doc.cells if c.cell_type=='code')
nb.write(doc,'FPV800-duel.executed.ipynb')
exporter=HTMLExporter(template_name='lab',exclude_input=True,exclude_input_prompt=True,exclude_output_prompt=True)
exporter.mathjax_url='';exporter.require_js_url='';exporter.jquery_url=''
body,_=exporter.from_notebook_node(doc)
body=re.sub(r'<script\b[^>]*>.*?</script\s*>','',body,flags=re.S|re.I)
body=body.replace('<title>Notebook</title>','<title>Sol and Terra · CertusPro-NX at 800 kb/s</title>')
body=body.replace('</head>','''<style>
body.jp-Notebook{max-width:1300px;margin:auto;padding:14px 20px 64px}
body .jp-RenderedHTMLCommon{line-height:1.6}body .jp-RenderedHTMLCommon p{max-width:102ch}
body .jp-RenderedHTMLCommon h2{border-top:1px solid #bad1dc;padding-top:24px}
body img{border-radius:10px}body .jp-RenderedHTMLCommon th{color:#fff!important}
body .jp-RenderedHTMLCommon h1{font-size:2.45em;letter-spacing:-.035em;font-weight:650}
body .jp-RenderedHTMLCommon a{color:#00736d}</style></head>''')
Path('report.html').write_text(body)
print('PASS',sum(c.cell_type=='code' for c in doc.cells),'executed cells')
