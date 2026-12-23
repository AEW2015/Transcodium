"""Execute the offline report from the exported tables and physical receipts."""
from pathlib import Path
import os,sys,re,json,html,shutil
import nbformat as nb
from nbconvert import HTMLExporter
from nbclient import NotebookClient
C=Path(__file__).resolve().parents[1];D=C/'results'
for src,dst in [('implementation.json','route.json'),('verify/results.json','requester.json'),
                ('verify/cli-results.json','cli.json'),('motion/summary.csv','motion.csv'),('motion/selector.json','selector.json')]:
    shutil.copyfile(C/src,D/dst)
os.chdir(D)
cells=[]
def md(s):cells.append(nb.v4.new_markdown_cell(s))
def code(s):cells.append(nb.v4.new_code_cell(s))
md('# On-chip AV1 on CertusPro-NX\n\n**Hardware report  ·  Transcodium  ·  LFCPNX-100  ·  800 kb/s  ·  21 December 2026**\n\n'+Path('decision.md').read_text())
md('Watch the [keyframe loss experiment](key-recovery.mp4), [B, C and D on matched clips](transport.mp4), [pilot-view replays](pov.mp4), [A, B and C side by side](hardware-comparison.mp4) or [D live camera recording](camera-D.mp4). The MP4s are viewing copies. All scores use AV1 from the hardware runs. The [interactive viewer](viewer.html) links the display decision to the original packet times. Run this notebook in the results directory to check the exported data without accessing any device.')
code('''from pathlib import Path
import json,csv,math,html,hashlib
from statistics import mean
from IPython.display import display,HTML,Image
def read(f):return json.loads(Path(f).read_text())
def rows(f):
    with Path(f).open() as handle:return list(csv.DictReader(handle))
def picture(name):display(Image(filename=name,width=1120))
def fmt(x):
    if x is None or x=='':return '—'
    if isinstance(x,float):return f'{x:,.3f}' if abs(x)<1 else f'{x:,.2f}'
    return html.escape(str(x))
def table(data,columns):
    def tr(r):return '<tr>'+''.join('<td style="text-align:right;padding:7px 9px;border-bottom:1px solid #8296a750">'+fmt(r.get(k))+'</td>' for k,t in columns)+'</tr>'
    heads=''.join('<th style="white-space:nowrap;background:#153044;color:#ffffff;padding:8px 9px">'+t+'</th>' for k,t in columns)
    display(HTML('<div style="overflow-x:auto"><table style="font-variant-numeric:tabular-nums;font-size:13px"><thead><tr>'+heads+'</tr></thead><tbody>'+''.join(map(tr,data))+'</tbody></table></div>'))
profiles,scenes,live,counts=map(read,['profiles.json','scenes.json','camera.json','summary.json'])
def members(p):return [s for s in scenes if s['scene']!='cam' and all(s[k]==p[k] for k in ('group','arch','height','fps'))]
for p in profiles:
    subset=members(p)
    assert len({s['scene'] for s in subset})==len(subset)==16
    for k in ('held_vmaf','held_ssim','kbps','d50_vmaf','d50_ssim','pov_d50'):
        assert math.isclose(p[k],mean(s['d50_vmaf'] if k=='pov_d50' else s[k] for s in (subset[:4] if k=='pov_d50' else subset)),abs_tol=1e-7)
    for k in ('coded','d50_late','d50_fresh','d50_track_match','d50_object_match','d50_word_match','window_fail'):
        assert p[k]==sum(s[k] for s in subset)
assert len(profiles)==30 and counts['cases']==210
print(len(profiles),'hardware profiles checked across 16 videos each')
label=[('arch','FPGA'),('height','Lines'),('fps','Hz')]
quality=[('kbps','kb/s'),('worst_kbps','Peak 1 s'),('held_vmaf','VMAF'),('held_ssim','SSIM'),('d50_vmaf','50 ms VMAF'),('d50_ssim','50 ms SSIM'),('pov_d50','POV 50 ms')]
latency=[('coded','Coded'),('throughput_fps','Replay fps'),('p95_ms','Ready p95 ms'),('delay_p95','Arrival p95 ms'),('d33_late','Late 33'),('d50_late','Late 50'),('d67_late','Late 67'),('d50_unused','Unused 50'),('window_fail','Over 800')]
short=[p for p in profiles if p['group'] in ('board','boardC') and p['fps']==30]
extended=[p for p in profiles if p['group'] in ('confirm','boardC-extended')]
full=[p for p in profiles if p['group']=='boardC-full']
print('Physical C image',counts['sha256'])''')
sys.path.insert(0,str(C.parent))
from D.bench.extra import addenda
addenda(md,code)
md('''## What changed in the FPGA

A uses intra coding. B reads and returns the previous reconstructed picture through host DRAM. C keeps B’s inter encoder and one reference in FPGA memory. Each block replaces its predecessor after the final read. C includes neither a second frame buffer nor motion search. A failed in-place update requires a fresh key.

The file generator prepares 640 × 360 and 854 × 480 on the host using Lanczos. Live input uses host area averaging. The FPGA accepts native I420, uses neutral padding, codes the tile and returns it through PCIe. The host adds AV1 headers. The chosen 480p layout stores 1,792 blocks of 272 bytes each. The 540p, 720p and 1080p measurements in the original A/B report belong to different images. C supports only the two sizes shown here.''')
code("""picture('onchip.png')
impl=rows('implementation.csv')
table(impl,[(k,k) for k in ('design','stage','LUT4','FF','slices','EBR','LRAM','MULT9','ACC54')])
table(impl,[(k,k) for k in ('design','setup_hot_ns','setup_cold_ns','hold_cold_ns','cover_pct')])
for p in paired:
    if p['arch']=='D':p['onchip_ref_MBps']=59*{360:261120,480:487424}[p['height']]/1e6
table(short+[p for p in paired if p['arch']=='D' and p['window']=='first second'],label+[('ref_MBps','LAST external MB/s'),('onchip_ref_MBps','LAST local MB/s'),('h2c_MBps','H2C MB/s'),('c2h_MBps','C2H MB/s'),('dma_ms_p95','DMA p95 ms')])
table(allab,label+[('ref_MBps','LAST external MB/s'),('h2c_MBps','H2C MB/s'),('c2h_MBps','C2H MB/s'),('dma_ms_p95','DMA p95 ms')])""")
md('''The 83⅓ MHz codec and 250 MHz DMA paths were checked at both setup corners and the fast hold corner. The timing report retains the original shell coverage exclusions. The inherited tool warnings for ignored asynchronous-register attributes limit what timing can establish about the clock crossings. Read the raw audit and implementation notes for details.

Bandwidth columns count scheduled bytes at 30 fps. The 59 reference transfers per 30-picture group comprise 30 writes and 29 reads. The local rate is calculated from accepted picture counts and the RTL access pattern. C’s 16-byte rolling check observes writes. It never enters the AV1 stream. PCIe transfers remain fixed-size, including padding. The tables exclude PCIe framing overhead.''')
md('''## Identical clips on the three designs

The short benchmark uses source ticks 0–29 on all three FPGA images. Source and native input hashes agree within every matched pair. Scores compare visible decoded pictures, cropped then resized with bicubic interpolation, against the original 1080p timeline. VMAF v0.6.1 and float SSIM use the same reference for both sizes. Means give each video equal weight. Low absolute VMAF scores and scores near zero limit what small differences can establish.''')
code("""table(short,label+quality)
table(short,label+latency)
picture('board-01.jpg')
picture('radar-held.png')""")
md('''## Is C as good as B?

The second comparison uses frames 405–494 in each of the 16 sources. Each encoder starts a new GOP at the window boundary. B uses the dedicated repeat without concurrent scoring. Different FPGA runs can produce different packets because block budgeting depends on when byte counts become available. The standalone RTL comparison removes this source of variation.

Deltas below are C minus B. Each interval is the 2.5th to 97.5th percentile across 20,000 paired resamples of 16 clips with replacement. These describe sensitivity to clip selection. They do not establish statistical equivalence. Absolute difference gives each clip equal weight before averaging.''')
code("""table(extended,label+quality)
table(extended,label+latency)
changes=[x for x in read('deltas.json') if x['fps']==30]
pairs=rows('paired.csv')
for x in changes:
    sel=[p for p in pairs if p['window']==x['window'] and int(p['height'])==x['height'] and int(p['fps'])==30]
    assert len(sel)==16 and abs(mean(float(p['C_d50_vmaf'])-float(p['B_d50_vmaf']) for p in sel)-x['d50_vmaf_mean'])<1e-8
table(changes,[('window','Window'),('height','Lines'),('identical','Same stream / 16'),('held_vmaf_mean','Δ VMAF'),('d50_vmaf_mean','Δ 50 ms'),('d50_vmaf_low','Low'),('d50_vmaf_high','High'),('d50_vmaf_absolute','Abs. Δ'),('d50_ssim_mean','Δ SSIM'),('service_ms_mean','Δ ready ms')])
picture('radar-deadline.png')""")
md('''## Sustained C runs

The full replays cover the complete 45-second Bando and 15 other 30-second files, including any loops in the source suite. There are 14,850 source ticks per resolution. These C-only results have no matched full-length B run. A 30 fps replay uses prerecorded, pre-sized input submitted as fast as the device completes it. Replay fps is the mean of measured completion rates over the clips. The 30 Hz schedule defines the video bitrate. Camera fps below is measured separately.

For file deadlines the model feeds each measured service interval into a serial encoder at 30 Hz. A separate FIFO serializes each complete AV1 packet at 10 µs per byte. At each source deadline it shows the newest eligible frame, holds an older frame if needed and gives a blank a zero score. Late pictures can still appear later. “Unused” counts coded pictures never shown on the measured timeline. The 33 and 67 ms columns use exact one- and two-tick deadlines. No RF overhead, loss, decoder or scanout time is included.''')
code("""assert all(p['frames']==p['coded']==14850 for p in full)
table(full,label+quality)
table(full,label+latency)
picture('radar-full.png')
picture('pov-03.jpg')
table(members(next(p for p in full if p['height']==480)),[('scene','ID'),('video','480p full replay'),('coded','Frames'),('kbps','kb/s'),('peak_kbps','Peak 1 s'),('held_vmaf','VMAF'),('d50_vmaf','50 ms VMAF'),('d50_ssim','SSIM 50'),('delay_p95','Arrival p95'),('d50_late','Late 50')])""")
md('''## Tracking, detection and readability

For each clip the task checks start at the middle tick. They use the 50 ms presentation and source-generated proxy labels. A reference corner must survive ten forward and backward Lucas–Kanade transitions with a 4-pixel tolerance. Object matching uses YOLOX with a 0.25 confidence threshold and same-class IoU of at least 0.5. Tesseract compares normalized English words of two or more characters above or at 80 confidence with a 0.3 overlap threshold. Counts pool the 16 videos. These checks sample one window per video. They cannot establish obstacle visibility throughout a flight.''')
code("""def task(q):
    out=dict(q)
    for title,prefix in [('tracks','track'),('boxes','object'),('words','word')]:
        out[title]=str(q['d50_'+prefix+'_match'])+' / '+str(q['d50_'+prefix+'_ref'])
    return out
cols=[('tracks','Tracks'),('boxes','Detections'),('words','Words'),('d50_object_precision','Box precision')]
table([task(p) for p in short+extended+full+[r for r in paired if r['host']=='reuse']],[('group','Run')]+label+cols)
table([task(p) for p in policy],name+cols)
table([task(p) for p in allab if p['height']>480],label+cols)
table(newlive,camcols+[(k,k) for k in ('track_match','track_ref','object_match','object_ref','word_match','word_ref')])
pov=[task(s) for p in full for s in members(p)[:4]]
pov.extend(task(s) for s in newclips if s['arch']=='D' and s['frames']==30 and s['scene'] in ('01','02','03','04'))
table(pov,[('arch','FPGA'),('height','Lines'),('video','Full C or first second D'),('d50_vmaf','50 ms VMAF')]+cols)
picture('board-16.jpg')""")
md('''## Initial CrossLinkU camera sessions on B and C

The six short sessions per B or C design alternate host paths and resolutions. C also ran 960 validated camera inputs at 480p with synchronous raw-file logging. A second physical session tested 480p, 360p and 480p with 960 inputs each. Host RAM retained the recording until acquisition finished. This leaves the encoder and its internal reference memory unchanged. The live camera and replayed camera controls are separate. Use camera comparisons to assess timing. Scene content and activity can vary between captures. Live time starts at dequeue and includes host preparation. The capture queue keeps only the newest waiting picture. Missing source IDs, incomplete USB slots, encoder skips and decoder drops are recorded separately. The chart does not reproduce flight motion.''')
code("""camera=[('arch','FPGA'),('height','Lines'),('resize','Host prep'),('logging','Log'),('frames','Input')]
table(live,camera+[('coded','Coded'),('input_fps','Input fps'),('actual_fps','Output fps'),('gaps','ID gaps'),('incomplete','USB partial'),('skips','Skips'),('decoder_drops','Decode drops')])
table(live,camera+[('kbps','kb/s'),('ready_ms','Ready p95'),('wire_ms','Arrival p95'),('late','Late 50'),('unused','Unused'),('vmaf','VMAF'),('ssim','SSIM'),('d50_vmaf','50 ms VMAF'),('d50_ssim','50 ms SSIM')])
table(live,camera+[('max_in_gap','Longest input gap ms'),('max_ready','Worst ready ms'),('max_wire_gap','Largest arrival gap ms'),('late67','Late 67 ms')])
picture('live.jpg')""")
md('''## Alternative rates on C

The short trials retain a 30 Hz source and deliberately omit input ticks to produce 24, 20 or 15 fps. The display holds the previous picture between coded frames. Lower rates allow larger packets but increase serialization time and reduce the frequency of motion updates.''')
code("""alts=[p for p in profiles if p['group']=='boardC']
table(alts,label+[('planned_skips','Planned skips'),('kbps','kb/s'),('selected_vmaf','Selected VMAF'),('held_vmaf','Held VMAF'),('d50_vmaf','50 ms VMAF'),('delay_p95','Arrival p95'),('d50_late','Late'),('d50_fresh','Fresh / 480')])""")
md('''## Motion search experiment

The separate selector sees decoded LAST from the earlier B hardware and evaluates luma prediction on 464 inter pictures. Nine aligned offsets preserve block-sized chroma. The gated selection requires a reduction of at least one luma level on average per pixel. A lower sum of absolute differences can reduce prediction error. AV1 motion syntax, vector bit costs, altered reconstruction and timing could change the final result. The tested B, C and D hardware all use zero displacement.''')
code("""mv=rows('motion.csv')
table([r for r in mv if r['mode'] in ('fixed','all4','aligned16','even4','even8','all16')], [('mode','Search'),('radius','Radius px'),('step','Stride px'),('candidates','Candidates'),('reduction_pct','SAD reduction %'),('gated_reduction_pct','Gated %'),('clear_pct','Switched %')])
sel=read('selector.json')
print(sel['blocks'],'blocks in standalone Verilator test,',sel['cycles_per_block'],'cycles per block without stalls')""")
md('''## Original C hardware evidence and checks

The write check is a compact observation of the reconstructed reference, separate from the memory read path. Both AV1 decoders independently reproduced the padded pictures for comparison. The RAM test and requester simulation exercised actual read data under stalls. Simulation evidence is separate from physical receipts. The original image and the stock driver were restored after the measurements.''')
code("""load,restore=map(read,['trial-receipt.json','rollback-receipt.json'])
for p in (load,restore):
    assert p['part']=='LFCPNX-100' and p['load_verified'] and p['exit']==0 and not p['flash_programmed']
    print(p['start'],p['part'],p['port'],p['sha256'])
assert counts['sha256']==load['sha256'] and counts['restored']==restore['sha256']
parity=rows('parity.csv')
assert all(r['same_packets']==r['same_cycles']==r['same_trace_and_tiles']=='True' for r in parity)
print('Codec-only parity',sum(int(r['pictures']) for r in parity),'pictures')
assert all(read(n)['status']=='PASS' for n in ('requester.json','cli.json','last.json'))
ref=read('last.json')
assert not read('checks.json')['issues'] and not ref['issues']
assert sum(t['pictures'] for t in ref['groups'].values())==counts['encoded']
assert sum(t['passed'] for t in ref['groups'].values())==counts['cases']
print('Independent decoders',ref['decoders'])
print('Verified reference checks',counts['encoded'],'pictures across',counts['cases'],'hardware runs')
print('1 s window overruns',counts['over_rate'],'| decoder drops',counts['decoder_drops'])
for f in ('profiles.csv','paired.csv','camera.csv','implementation.csv','last.json','checks.json'):
    print(hashlib.sha256(Path(f).read_bytes()).hexdigest(),f)""")
doc=nb.v4.new_notebook(cells=cells)
doc.metadata.kernelspec=dict(name='scu200-camera',display_name='Python (SCU200 Camera)',language='python')
NotebookClient(doc,kernel_name='scu200-camera',timeout=120).execute()
nb.validate(doc)
assert all(c.execution_count and not any(o.output_type=='error' for o in c.outputs) for c in doc.cells if c.cell_type=='code')
nb.write(doc,'On-chip-AV1.executed.ipynb')
exporter=HTMLExporter(template_name='lab',exclude_input=True,exclude_input_prompt=True,exclude_output_prompt=True)
exporter.mathjax_url='';exporter.require_js_url='';exporter.jquery_url=''
body,_=exporter.from_notebook_node(doc)
body=re.sub(r'<script\b[^>]*>.*?</script\s*>','',body,flags=re.S|re.I)
body=body.replace('<title>Notebook</title>','<title>On-chip AV1 • CertusPro-NX</title>')
body=body.replace('</head>','''<style>body.jp-Notebook{max-width:1280px;margin:auto;padding:16px 18px 48px}
body .jp-RenderedHTMLCommon{line-height:1.6}body .jp-RenderedHTMLCommon p{max-width:100ch}
body .jp-RenderedHTMLCommon h2{border-top:1px solid #b2c7d5;padding-top:22px}
body img{border-radius:10px}body .jp-RenderedHTMLCommon th{color:#fff!important}</style></head>''')
Path('report.html').write_text(body)
print('PASS',sum(c.cell_type=='code' for c in doc.cells),'executed cells')
