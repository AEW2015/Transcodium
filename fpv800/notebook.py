"""Build the portable, executed report. All experiment and device actions live outside this notebook."""
import json, csv, os, sys, re, nbformat as nb, hashlib,html
from nbconvert import HTMLExporter
from nbclient import NotebookClient
from pathlib import Path
D=Path(__file__).resolve().parent/'reports'
get=lambda p:json.loads(p.read_text())
profiles=get(D/'profiles.json')
cells=[]
def md(s): cells.append(nb.v4.new_markdown_cell(s))
def code(s): cells.append(nb.v4.new_code_cell(s))
def exists(group,a=None):return any(q['group']==group and (not a or q['arch']==a) for q in profiles)
def show(title,body):md('## '+title+'\n\n'+body)
md('# 800 kb/s AV1 for low-latency FPV\n\n**Transcodium · CertusPro-NX LFCPNX-100 · 21 December 2026**\n\n'+(D/'decision.md').read_text())
md('The numerical tables below are recomputed from the exported scene records. Run all cells from the reports directory to check the summary again. Device access stays in the separate bench scripts. The [frame explorer](frames.html) relates individual packet sizes and timing to displayed quality. The [interactive comparison](radar.html) has a linear scale option and all 16 scores for each layer.')
code('''from pathlib import Path
from statistics import mean
import csv, json, html, hashlib, math
from IPython.display import Image, HTML, display
d = Path.cwd()
if not (d/'profiles.json').exists(): d = d/'reports'
def read(file):
    with (d/file).open() as f: return list(csv.DictReader(f))
profiles = json.loads((d/'profiles.json').read_text())
scenes, camera = read('scenes.csv'), read('camera.csv')
def pick(group='sim', rate=None):
    return [q for q in profiles if q['group']==group and (rate is None or q['fps']==rate)]
def members(q):
    return [s for s in scenes if s['group']==q['group'] and s['scene']!='cam' and s['arch']==q['arch'] and int(s['height'])==q['height'] and int(s['fps'])==q['fps']]
for q in profiles:
    batch=members(q)
    assert len(set(x['scene'] for x in batch))==len(batch)==16
    for k in ('held_vmaf','held_ssim','kbps','d50_vmaf'):
        assert math.isclose(q[k],mean(float(x[k]) for x in batch),abs_tol=1e-6)
    for k in ('track_match','object_match','word_match','decoded','window_fail'):
        assert sum(int(x[k]) for x in batch)==q['coded' if k=='decoded' else k]
assert len(pick('sim',30))==10
print(f'{len(profiles)} complete profiles checked • {len(scenes)-len(camera)} clip rows • {len(camera)} camera rows')
def fmt(v):
    if v in (None,''):return '—'
    if isinstance(v,float):return f'{v:,.3f}' if abs(v)<1 else f'{v:,.2f}'
    return html.escape(str(v))
def table(data, fields):
    def row(q):
        return '<tr>'+''.join('<td style="text-align:right;padding:7px 10px;border-bottom:1px solid #93a4b750">'+fmt(q.get(k))+'</td>' for k,_ in fields)+'</tr>'
    h=''.join('<th style="white-space:nowrap;background:#142a40;color:white;padding:8px 10px">'+name+'</th>' for _,name in fields)
    display(HTML('<div style="overflow-x:auto"><table style="font-size:13px;font-variant-numeric:tabular-nums"><thead><tr>'+h+'</tr></thead><tbody>'+''.join(row(q) for q in data)+'</tbody></table></div>'))
def figure(name):
    display(Image(filename=str(d/name),width=1100))
label = [('arch','Design'),('height','Lines'),('fps','Hz')]
quality = [('kbps','kb/s'),('worst_kbps','Peak 1 s'),('held_vmaf','Held VMAF'),('held_ssim','SSIM'),('pov_vmaf','POV VMAF'),('d50_vmaf','50 ms VMAF'),('d50_ssim','50 ms SSIM')]
task = [('track_match','Tracks'),('track_ref','Source'),('object_match','Boxes'),('object_ref','Source'),('object_precision','Precision'),('word_match','Words'),('word_ref','Source'),('article_match','Article words')]
def rounded(data):
    return [{k:float(v) if isinstance(v,str) and '.' in v and v.replace('.','',1).isdigit() else v for k,v in q.items()} for q in data]''')
show('Two independent data paths',"""Both variants derive from commit `6086809`. They use one AV1 lane, native input and no FPGA scaler. The host supplies each raster, arranges 16×16 blocks in Morton order, pads to 64×64 boundaries, wraps AV1 headers and crops decoded padding. A stores 16 blocks and spatial DC edges. B codes differences against the last reconstructed picture and returns the new reference to host DRAM over PCIe. It uses collocated prediction without motion search and a one-second key interval. A can recover with the next complete picture. B depends on its reference until the next key.

The blocks below show mapped LUT4 area on the same scale. Clock-domain and board-shell logic are included. A uses 23 EBRs and B uses 29. Each uses one LRAM and 153 MULT9 equivalents. The design targets 250 MHz for PCIe and 83⅓ MHz for the codec. Timing coverage appears below.""")
code("figure('architecture.png')\ntable(read('implementation.csv'),[(k,k) for k in read('implementation.csv')[0]])")
md((D/'implementation.md').read_text())
show('Measurement protocol',"""The [continuous-footage edition](suite.csv) contains 14,850 source frames. SHA-256 checks passed for every full I420 input. The primary screen uses frames 0–29 of each raw file, plus a matched camera excerpt from indices 40–69. The longer test uses frames 405–494 at two sizes and crosses Bando’s cut at frame 450. Clip means give clips equal weight. Counts pool all eligible samples and latency percentiles pool individual pictures. Camera results are separate. All rates use decimal units.

Host Lanczos resizing for file replay supplies 640×360, 854×480, 960×540, 1280×720 or 1920×1080. For each compressed stream dav1d and libaom must decode the expected count and agree after visible cropping and bicubic conversion to the same 1080p display. VMAF v0.6.1 and float SSIM use the original presentation timeline and 8-bit I420 without range conversion. Native VMAF uses the matching native raw input and should only be compared within a size.

I chose 50 ms as a short comparison budget. I also count presentation events at 33⅓ and 66⅔ ms. A timeline tick represents 1/30 s. Lower rates select source indices by rounding down the nominal sample time to a tick. Held quality repeats the last coded frame. The deadline model adds a FIFO link carrying complete AV1 packets at 800,000 bits/s, or 10 µs per byte. At each deadline it displays the latest available source ID no newer than the current tick. Cold-start blanks score zero. Late pictures can become useful on a later tick. Counts of late packets, unused packets, planned omissions and decoder failures answer different questions. The model excludes radio overhead, losses, exposure, decode, display processing and scanout. No result measures glass-to-glass latency. A repeated picture can score better on a particular tick, so deadline VMAF can occasionally exceed held VMAF. Fresh-picture counts provide a separate check on responsiveness.""")
if exists('board'):
    show('Board measurements',"""These replays use actual OBU bytes and measured host time from a supplied native frame through packing, driver transfer, parsing and packet wrapping. Input batches are unpaced. Completion FPS measures throughput. Nominal kb/s assumes the requested source cadence. The 50 ms calculation replays measured service times in order, queuing work when the FPGA falls behind. In particular, the B 1080p queue grows for the entire one-second trial. Its delay depends on this window length. Scoring ran concurrently with some alternate-rate and longer replays. The primary 30 fps runs preceded the concurrent scoring jobs for their respective boards. Bandwidth in MB/s includes fixed transfer padding for host-to-card (H2C) and card-to-host (C2H). LAST counts useful reference traffic inside those transfers. The @30 columns give required traffic for 30 fps. Test rates divide actual bytes by each unpaced batch time from first input to last output. A fast bench can produce more than 800 kb/s in this mode. The 800 kb/s test uses the source clock, including headers and excluding transport padding. Completion fps excludes first-picture warm-up. The exact column compares complete streams with ideal core simulation. Entropy feedback can change under DMA backpressure.""")
    code("""hw=pick('board',30)
table(hw,label+quality+[('window_fail','Over 800'),('core_matches','Exact /16')])
table(hw,label+[('actual_fps','Completion fps'),('dma_ms_p95','DMA p95 ms'),('p95_ms','Ready p95 ms'),('delay_p95','Wire p95 ms'),('d50_late','Late'),('d50_unused','Unused'),('d50_blank','Blank'),('decoder_drops','Decode drops')])
table(hw,label+[('d33_fresh','Fresh 33 ms'),('d50_fresh','Fresh 50 ms'),('d67_fresh','Fresh 67 ms'),('d50_repeats','50 ms repeats'),('d50_blank','Blank'),('frames','Ticks')])
table(hw,label+[('h2c_MBps','H2C @30'),('c2h_MBps','C2H @30'),('read_MBps','LAST read @30'),('write_MBps','LAST write @30'),('observed_h2c_MBps','Test H2C'),('observed_c2h_MBps','Test C2H'),('observed_ref_MBps','Test LAST'),('observed_kbps','Test kb/s')])""")
    if len([r for r in profiles if r['group']=='board' and r['fps']==30])==10:
        if (D/'latency.png').exists(): code("figure('latency.png')")
        code("figure('fpga-quality.png')\nfigure('fpga-delivery.png')")
    if any(x['fps']!=30 for x in profiles if x['group']=='board'):
        code("table([x for x in pick('board') if x['fps']!=30],label+quality+[('actual_fps','Completion fps'),('delay_p95','Wire p95 ms'),('d50_late','Late'),('planned_skips','Planned skips'),('window_fail','Over 800')])")
    code("table(hw,label+task+[('tracking_pov','POV track fraction')])")
    code("""motion=[q for q in scenes if q['group']=='board' and q['fps']=='30' and q['scene'] in ('01','02','03','04') and q['arch']=='B' and q['height'] in ('360','480')]
table(rounded(motion),label+[('video','POV clip'),('held_vmaf','Held VMAF'),('d50_vmaf','50 ms VMAF')]+task[:4])""")
    md("The first recognition table uses the held pictures. The next uses the pictures available at 50 ms. Counts use identical source labels, including the same 11-frame tracking window.")
    code("table(hw,label+[('d50_'+k,v) for k,v in task[:-1]])")
    if exists('board-extended'):
        md("The second bench window covers three seconds per video at two sizes. It exercises refresh boundaries and a scene cut. The peak measures every sliding 30-tick interval.")
        code("table(pick('board-extended'),label+quality+[('actual_fps','Completion fps'),('delay_p95','Wire p95 ms'),('window_fail','Over 800'),('d50_late','Late'),('track_match','Tracks'),('track_ref','Source')])")
    if (D/'board-comparison.mp4').exists():
        md("View the [FPGA replay alongside the sources](board-comparison.mp4). This viewing copy uses a shared frame ID across all three images. The rightmost column uses the external reference.")
        code("figure('board-samples.jpg')")
    if (D/'confirm-profiles.csv').exists():
        md((D/'retest.md').read_text())
        code("""isolated=rounded(read('confirm-profiles.csv'))
grouped=rounded(read('confirm-live.csv'))
assert len(isolated)==2 and len(grouped)==3 and len(read('confirm-camera.csv'))==6
assert sum(int(x['coded']) for x in isolated+grouped)==3420
assert all(int(x['d50_late'])==0 for x in isolated)
table(isolated,label+quality+[('delay_p95','Wire p95 ms'),('d50_late','Late'),('same_obu','Exact replays')])
table(grouped,[('height','Lines'),('resize','Host path'),('coded','Coded'),('gaps','Gaps'),('skips','Skipped'),('actual_fps','FPS'),('kbps','kb/s'),('ready_ms','Ready p95 ms'),('wire_ms','Wire p95 ms'),('late','Late'),('d50_vmaf','50 ms VMAF'),('d50_ssim','50 ms SSIM')])""")
        md("[Isolated clips](confirm-scenes.csv) · [Six separate live runs](confirm-camera.csv) · [Time and rate checks](confirm-checks.json)")
show('Codec simulation and transport sensitivity',"""Each row includes 480 input ticks. The 50 ms columns in the first table use actual core cycles at the targeted clock, an ideal source and sink, and the serialized link. The second table replaces core time with the mean full-requester simulation time for that size. Those separate tests used synthetic input for A and three Bando pictures for B. Rate control can change bytes with scheduling, so this is a timing sensitivity test using the same original packets. B needs 1, 1, 2, 2 and 5 LPC7 transactions per picture as resolution rises. At one transaction per 30 Hz tick the fixed traffic is 94.00 MB/s inbound and 15.73 MB/s outbound. Each inter block reads and replaces 272 reference bytes. For larger B profiles the segmented return omits eight padding bytes per block.""")
code("""sim=pick('sim',30)
table(sim,label+quality+[('native_vmaf','Native VMAF'),('resample_vmaf','Resize only'),('over_picture','Over per-frame share')])
table(sim,label+[('p95_ms','Core p95 ms'),('ref_MBps','LAST MB/s'),('path_ms','PCIe sim ms'),('path_delay_p95','Wire p95 ms'),('path_vmaf','50 ms VMAF'),('path_ssim','50 ms SSIM'),('path_d50_late','Late'),('path_d50_blank','Blank'),('path_d50_unused','Unused')])
figure('quality.png')
figure('delivery.png')""")
show('What survives in motion',"""The source supplies proxy labels. A track must start within 4 display pixels of a reference corner, pass forward/backward LK checks and stay within 4 pixels over ten transitions. YOLOX uses all COCO classes, confidence 0.25 and same-class IoU ≥ 0.5. English Tesseract compares normalized words using source confidence ≥ 80, at least two characters and IoU ≥ 0.3. Measurements use the held reconstruction at tick 15 and tracking through tick 25, with the analogous midpoint in longer runs. Only 7 of 65 reference boxes occur on the four POV clips. The scrolling article supplies 508 of 556 source words. These results measure consistency with the source models and do not establish human readability or obstacle safety.""")
code("""table(sim,label+task+[('tracking_pov','POV track fraction')])
pov=[q for q in scenes if q['group']=='sim' and q['height'] in ['360','480'] and q['scene'] in ['01','02','03','04']]
table(rounded(pov),label+[('video','POV clip'),('held_vmaf','VMAF'),('held_ssim','SSIM')]+task[:4])""")
show('Cadence, quantization and receiver experiments',"""The alternate trials use the same source second and the same 800 kb/s target. The following deadline results include codec and wire time. Larger low-rate packets take longer to serialize. The Q120 and Q240 trials use changed quantization in RTL. Only Q160 was selected for board implementation. The two optional display filters act after decoding. Their processing time is outside the latency model.""")
code("""table(pick('alt'),label+quality+[('delay_p95','Wire p95 ms'),('coded','Coded'),('planned_skips','Held ticks'),('d50_late','Late'),('d50_unused','Unused')])
table([dict(q,experiment=q['group']) for q in profiles if q['group'] in {'q120','q240','extended','key6','prefilter'}],[('experiment','Run')]+label+quality+[('window_fail','Over 800'),('track_match','Tracks'),('object_match','Boxes')])
filters=read('filters.csv')
table(rounded(filters),[(k,k) for k in filters[0]])""")
md((D/'tuning.md').read_text())
show('What happens after one lost picture',"""This decoder experiment removes the entire AV1 temporal unit at zero-based index 9 from each 30-picture simulation. The display holds its predecessor once. Both decoders must agree after the omission. The intact stream is the reference for counting changed pictures. Period is the key interval in coded pictures. Scores use the original 1080p video. For B at period 30, differences persist until the end of the 700 ms observation window. The shorter refresh restores exact reconstruction at index 12. The test excludes corrupted packets, burst losses, radio retransmission and feedback.""")
code("lost=read('loss.csv')\ntable(rounded(lost),[(k,k) for k in lost[0]])")
show('Camera and visual checks',"""The camera views a stationary test chart. The first comparison reuses identical CrossLinkU input frames on both RTL paths. The source and decoded samples below are aligned by input ID. The [17-second comparison](sim-comparison.mp4) is a viewing copy. The [executed input monitor](input-monitor.ipynb) shows Jupyter submission speed and incomplete USB slots.""")
code("""table(rounded([q for q in camera if q['group']=='sim']),label+[('kbps','kb/s'),('held_vmaf','VMAF'),('held_ssim','SSIM'),('path_vmaf','50 ms PCIe sim'),('track_match','Tracks'),('track_ref','Source'),('object_match','Boxes'),('object_ref','Source'),('word_match','Words'),('word_ref','Source')])
figure('sim-samples.jpg')""")
if any(x['group']=='board-live' for x in csv.DictReader((D/'camera.csv').open())):
    md("""The direct hardware runs use separate 90-valid-frame camera sessions, host area resizing, one queued frame and the newest available input. Dequeue-to-complete time includes host processing. The deadline clock uses measured dequeues and packet completions. Missing camera IDs have no reference image and are counted separately. Incomplete carrier counts can overlap source gaps. Wall fps and kb/s use all completed pictures from the first dequeue through the last packet, including drain. Completion fps uses the time between first and last completions and excludes the first picture from the count. For live input, a one-second window ends at each packet completion and excludes the left endpoint. At 30.17 fps a window can contain 31 pictures. All five live A sessions produced 60 over-budget completion windows each, peaking at 817.81 kb/s. B had none. An actual link needs a pacer. A one-second mean or a packet under its nominal share cannot enforce a sliding window. The USB monitor and each live trial use different capture sessions. The 960-frame notebook preview recorded 99 ID gaps and 100 incomplete carriers at 25.23 kernel submissions per second. This illustrates why the short direct camera trials cannot establish sustained input reliability.""")
    code("""live=rounded([q for q in camera if q['group']=='board-live'])
table(live,label+[('camera_fps','Input fps'),('actual_fps','Completion fps'),('encoded_fps','Wall fps'),('kbps','kb/s'),('p95_ms','Ready p95 ms'),('delay_p95','Wire p95 ms'),('gaps','ID gaps'),('usb_incomplete','Incomplete'),('encode_skips','Skipped'),('decoder_drops','Decode drops')])
table(live,label+[('peak_kbps','Peak 1 s'),('window_fail','Over 800'),('d50_late','Late'),('d50_unused','Unused'),('d50_blank','Blank'),('observed_h2c_MBps','H2C MB/s'),('observed_c2h_MBps','C2H MB/s'),('observed_ref_MBps','LAST MB/s')])
table(live,label+[('held_vmaf','VMAF'),('held_ssim','SSIM'),('d50_vmaf','50 ms VMAF'),('d50_ssim','50 ms SSIM')]+task[:-1])""")
show('Evidence and reproduction',"""[All scene rows](scenes.csv) · [Profile summaries](profiles.csv) · [Camera records](camera.csv) · [Route checks](implementation.csv) · [Suite manifest](manifest.csv) · [Stage timings](../B/service.csv) · [Workflow](../README.md)

The `evidence` folders contain native OBUs, byte counts, source hashes, cycles or device timestamps, presentation IDs and per-frame quality. The unmodified r7s8 encoder has [separate bench results](control.csv). Its lowest-rate output is a 2 Mb/s profile. No control scores enter the 800 kb/s rankings.""")
code("""for name in ['manifest.csv','scenes.csv','profiles.csv','camera.csv','implementation.csv','confirm-profiles.csv','confirm-camera.csv','architecture.svg','radar.html','frames.html']:
    print(hashlib.sha256((d/name).read_bytes()).hexdigest(),name)""")
doc=nb.v4.new_notebook(cells=cells)
doc.metadata.kernelspec=dict(name='scu200-camera',display_name='Python (SCU200 Camera)',language='python')
os.chdir(D)
NotebookClient(doc,kernel_name='scu200-camera',timeout=120).execute()
nb.validate(doc)
assert all(c.execution_count and not any(o.output_type=='error' for o in c.outputs) for c in doc.cells if c.cell_type=='code')
nb.write(doc,'FPV-800.executed.ipynb')
exporter=HTMLExporter(template_name='lab',exclude_input=True,exclude_input_prompt=True,exclude_output_prompt=True)
exporter.mathjax_url='';exporter.require_js_url='';exporter.jquery_url=''
body,_=exporter.from_notebook_node(doc)
body=re.sub(r'<script[^>]*src="https?://[^>]+></script>','',body)
from layout import layout
Path('study.html').write_text(layout(body))
print('PASS',sum(c.cell_type=='code' for c in doc.cells),'executed cells')
