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
md("""# Can a flight encoder leave room for the radio?
**Two physical CertusPro-NX encoders · 854 × 480 at 30 fps · 16 complete recordings**

This experiment budgets 784 kb/s for AV1 payload on a hypothetical 800 kb/s link. The remaining 16 kb/s is an assumption about overhead. The measurements combine a real host, physical FPGA and measured receiver processing with a modeled serial link.""")
md(Path('decision.md').read_text())
md("""[IEEE conference format](Transcodium-FPV800-IEEE.pdf) · [LUT-scaled FPGA comparison](utilization-print.pdf) · [Long-form white paper](Transcodium-FPV800.pdf) · [Complete data path](functional.pdf) · [Motion and memory](functional-memory.pdf) · [Change the bitrate, reserve or frame rate](scaling.html)""")
md("""## 1 · What changed?

Each encoder ran on its own SRAM image on one LFCPNX-100, in separate sessions. F holds one reconstructed LAST reference entirely on chip. H alternates two FPGA-attached LPDDR4 slots and reads each write back. Both retain the eleven-position integer motion search, a single logical LAST, Q160, motion price five and gain one. The host prepares native I420, controls keyframes and conditions luma before DMA. The FPGA predicts, transforms, quantizes, entropy-codes and reconstructs the next reference. The host assembles the AV1 packet including headers and enforces the sliding byte limit.

The **original** measurements come from the prior 800 kb/s study. The **control** runs those same images and the original 90-picture sender with a 784 kb/s payload limit. The **revised** images retune outer-block allocation and lower the tile threshold from 3,269 to 3,186 bytes. With 64 bytes of headroom the aim is 3,250 bytes for the assembled picture. A second set of physical screens on the revised images chooses a common sender profile. The fixed and regional receiver filters process identical packets in independently timed queues.""")
run('''from pathlib import Path
from IPython.display import HTML, Image, display
import html,hashlib,statistics as st,json,math
def read(name): return json.loads(Path(name+'.json').read_text())
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
portable=Path('../reference').is_dir() and Path('../SHA256SUMS').is_file()
source=Path('../reference') if portable else Path('../..')
def evidence_dir(r):
    return source/r['file'][3:] if r['file'].startswith('../') else Path('..')/r['file']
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
runs=('control','final')
summary={s:read(s+'_summary') for s in runs}
clips={s:read(s+'_scenes') for s in runs}
def choose(s,scope,a):return next(r for r in summary[s] if r['scope']==scope and r['arch']==a)
def series(scope):
    for a in 'FH':
        for s in runs:yield family(a)+(' • control' if s=='control' else ' • revised'),choose(s,scope,a)
def tablefields(name,cols,data):
    names,fields=cols
    if name:print(name)
    table(names,[[r[k] for k in fields.split()]for r in data])
def check_record(r):
    d=evidence_dir(r)
    assert sha(d/'verified.json')==r['receipts']
    for k,v in json.loads((d/'verified.json').read_text()).items():assert sha(d/k)==v
    meta=json.loads((d/'encode.json').read_text())
    assert meta['obu_sha256']==r['bitstream_sha256'] and meta['net_kbps']==784
    assert not (d/'stream.obu').exists()
for s in ('control','final','sweep','tune','extra'):
    for r in read(s+'_sessions'):check_record(r)
for s in runs:
    for a in 'FH':
        for focus in ('full','holdout'):
            cs=[r for r in clips[s] if r['scope']==focus and r['arch']==a]
            assert [r['scene']for r in cs]==[f'{i:02}' for i in range(1,17)]
            for category,sample in [('flight',cs[:2]),('suite',cs)]:
                z=choose(s,focus+'_'+category,a)
                for field in ('held_vmaf','held_neg','held_ssim','d50_vmaf','d50_neg','d50_ssim'):
                    assert math.isclose(z[field],st.mean(r[field]for r in sample))
        m=choose(s,'full_suite',a)
        assert m['packets']==14850 and m['checks_30']==14386
        assert max(m['peak_payload_second'],m['peak_completed_second'])<=98000
        assert m['fail_30']==m['encode_skips']==m['decoder_drops']==0
print('Verified the physical run records, aggregate scores, rate limits and decode counts.')
table('Design|Key interval limit|Pictures|Keyframes|Including cuts|Inter pictures|Keys %',
    [[label,r['cadence'],r['packets'],r['keys'],r['cuts'],r['inter'],100*r['keys']/r['packets']]for label,r in series('full_suite')])''')
md("""### How quickly could a receiver restart?

For each picture that has a later independent keyframe in the same recording, count the source ticks to that next keyframe. The tail after the final key, including that key itself, is excluded. These are opportunities to restart assuming the next key arrives intact. The experiment did not inject loss.""")
run("""tablefields('Keyframes and restart opportunities',('Run|Store|Scope|Initial|Cut|Periodic|Key bytes %|Max gap frames|Mean wait s|p95 wait s|Tail excluded',
    'run arch scope initial cuts periodic key_bytes_percent max_observed_interval mean_to_next_s p95_to_next_s tail_excluded'),read('cadence'))""")
md("""### Flight targets

The quality test equally weights Bando and Freestyle Peak, beginning at frame 540 of each recording. These are later segments of familiar clips. Sender and receiver selection use only the first 270 frames of each. The targets are VMAF ≥ 23 and SSIM ≥ 0.690 after the display filter, p95 below 42 ms for each complete flight and no delivered pictures later than 50 ms across the two complete flights. The suite columns include the remaining 14 files.""")
run("""tablefields('Four targets per design and display',('Store|Filter|VMAF|NEG|SSIM|Worst flight p95 ms|Flight late|Suite p95 ms|Suite late|Met',
 'arch display reserved_vmaf reserved_neg reserved_ssim worst_flight_p95_ms flight_late suite_p95_ms suite_late targets'),read('targets'))
picture('flight.png')""")
md("""## 2 · Picture quality and deadlines

We prepare native 854 × 480 on the host with Lanczos resampling of the matched 1920 × 1080 recordings. No FPGA scaler is present. All quality measurements compare the decoded, cropped picture enlarged to the original dimensions against that original. The unfiltered VMAF column ignores deadlines. VMAF 50 before the display filter holds the newest eligible picture at the 50 ms deadline. Display VMAF, VMAF NEG and SSIM include the chosen filter and its queue. VMAF NEG limits the credit for enhancement. A missing initial picture scores zero. Latency percentiles pool frames. Quality averages give each file one vote.""")
run("""comp=read('comparison')
for scope in ('holdout_flight','full_flight','holdout_suite','full_suite'):
    tablefields(scope.replace('_',' ').title(),('Store|Run|Net kb/s|Filter|VMAF|VMAF 50|Display VMAF|Display NEG|Display SSIM|p95 ms|Late',
        'arch run net display vmaf unfiltered50 d50_vmaf d50_neg d50_ssim delay_p95 late'),[r for r in comp if r['scope']==scope])""")
md("""### Clip comparisons

The radars use reserved frames. The table and bars use complete files. Each radar compares the control at the reduced payload rate, the revised sender with the fixed receiver and the revised sender with the regional receiver. The table shows how often the revised regional receiver and sender together improve each score. The same-stream comparison isolates the regional receiver on the revised packets.""")
run("""for a in 'FH':picture('radar-'+a+'.png')
print('Positive changes out of 16 recordings, with mean change')
out=[]
for a in 'FH':
    for b in ('original800','control784','same_stream'):
        ds=[r for r in read('changes_by_clip') if r['arch']==a and r['basis']==b and r['scope']=='full_clip']
        assert len(ds)==16
        out.append([family(a),b,*[v for k in ('d50_vmaf','d50_neg','d50_ssim') for v in (sum(r[k]>0 for r in ds),st.mean(r[k] for r in ds))]])
table('Store|Reference|VMAF ↑|Δ VMAF|NEG ↑|Δ NEG|SSIM ↑|Δ SSIM',out)
picture('changes.png')""")
run("""for a in 'FH':
    items=[r for r in clips['final'] if r['scope']=='full' and r['arch']==a]
    disp=[r for r in read('final_receiver_clips') if r['arch']==a and r['scope']=='full_clip' and r['process']=='filter']
    assert [x['scene'] for x in items]==[x['scene'] for x in disp]
    print(family(a),'• revised sender and regional display')
    table('Recording|kb/s|Keys|VMAF|VMAF 50|SSIM 50|Display VMAF|Display NEG|Display SSIM|p95 ms|Late',
          [[x['name'],x['kbps'],x['keys'],x['held_vmaf'],x['d50_vmaf'],x['d50_ssim'],y['d50_vmaf'],y['d50_neg'],y['d50_ssim'],y['delay_p95'],y['late']]for x,y in zip(items,disp)])""")
md("""## 3 · Rate, latency and dropped pictures

The sender includes AV1 headers in its budget. It can release a prefix while the tail waits for older bytes to expire. Whole packet completions and partial releases must each stay within 98,000 bytes per rolling wall-clock second. The contiguous 30-picture check is separate. Its duration can exceed one second when the sender stalls. A recording's nominal bitrate divides encoded bits by source duration. Completion FPS uses elapsed time between first and last packet completions.

The scheduled sender clock runs at 30 Hz. Arrival is computed at 98 bytes/ms after the measured releases with continuous serialization and a first-in, first-out queue. Delivery p95 includes scheduling, host work, PCIe DMA, encoding, pacing and serialization. The display numbers also add native receiver filtering. Unmeasured delays include capture, physical radio, decoding, resizing, vision inference and screen scanout.""")
run("""for scope in ('full_flight','full_suite'):
    print(scope.replace('_',' ').title())
    table('Design|kb/s|Completion fps|Skipped|Decode drops|Worst packet B|Above 3250|Peak 30 B|30 above 98k|Peak released B/s|Peak completed B/s',
        [[name,*[r[k] for k in ('kbps','receipt_fps','encode_skips','decoder_drops','peak_bytes','target_over_3250','max_rolling_bytes','rolling_over_98k','peak_payload_second','peak_completed_second')]] for name,r in series(scope)])
    table('Design|DMA p95|Produced p95|Gate p95|Released p95|Arrival p95|Max arrival|Late 33|Late 50|Late 67|Repeats at 50|Unused',
        [[name,*[r[k]for k in ('dma_p95','raw_ready_p95','gate_ms_p95','service_p95','delay_p95','delay_max','late33','late','late67','repeats','unused')]]for name,r in series(scope)])
picture('delay.png')""")
md("""Times are in milliseconds. A late picture can still be shown on a later tick. Repeats count identical consecutive source indices, and unused pictures never reached the display. The 33 and 67 ms columns use the respective earlier and later deadlines. A hard budget protects the network even when a queue makes flying impractical.""")
run("""caps=read('capacity')
assert len(caps)==88
for z in caps:
    if z['net_kbps']==784:
        ref=choose(z['run'],'full_'+z['scope'],z['arch'])
        assert abs(ref['delay_p95']-z['delay_p95_ms'])<.001 and ref['late']==z['late_50']
print('Payload sensitivity • revised full flights before display filtering')
tablefields('',('Store|Net kb/s|Reserved %|p95 ms|Max ms|Late|Late with 5 ms added','arch net_kbps reserved_percent delay_p95_ms max_ms late_50 late_plus5'),
    [r for r in caps if r['run']=='final' and r['scope']=='flight'])""")
md("""The sensitivity table changes only the serial service rate for the saved release times. Actual admissions remain the original 784 kb/s admissions. A new sender run at a different link budget can produce a different queue.""")
run("""tablefields('Late pictures after filtering in the primary 16-file runs',('Store|Clip|Index|Filter|Arrival ms|Wait ms|Service ms|Finished ms',
    'arch scene frame process arrival_ms waiting_ms service_ms display_ms'),read('display_late'))""")
md("""## 4 · What the receiver can recover

Each display path smooths decoded seams and restores luma detail without changing the encoder reference. The regional filter picks a mild or steep correction for each group of four pairs along a 16-pixel seam. The fixed filter always uses the steep correction. The independent tracking path smooths decoded pictures before feature extraction. The copy path times an identity operation. Quality, tasks and service time use each path's own display queue.""")
run("""for scope in ('holdout_flight','full_flight','full_suite'):
    data=[r for r in read('final_receiver') if r['scope']==scope and r['process']!='track']
    tablefields(scope.replace('_',' ').title()+' • current is fixed, filter is regional',
      ('Store|Path|VMAF 50|NEG 50|SSIM 50|Y PSNR|Cb PSNR|Cr PSNR|Service p95 ms|Total p95 ms|Late|Late +5 ms',
       'arch process d50_vmaf d50_neg d50_ssim psnr_y psnr_cb psnr_cr receiver_p95 delay_p95 late after5'),data)
table('Store|Mild corrections %|AQ 9 pictures|AQ 15 pictures',
    [[family(a),100*sum(r['frames']*r['mild_fraction'] for r in qs)/14850,sum(r['aq9'] for r in qs),14850-sum(r['aq9'] for r in qs)]
     for a in 'FH' for qs in [[r for r in read('allocation') if r['run']=='final' and r['arch']==a]]])""")
md("""### Tracking, objects and text

Ten predefined eleven-picture windows per complete file compare the displayed video to the same algorithms on the source. The tracking criterion uses a four-pixel trajectory tolerance with forward and reverse checks over ten transitions. YOLOX detections and Tesseract word matches use the first picture of each window. A dash means no source targets. The denominator is the algorithm's original output, so these comparisons cannot certify human readability or obstacle recognition.""")
run("""for scope in ('holdout_flight','full_flight','full_suite'):
    out=[]
    for a in 'FH':
        for s,method in [('control','current'),('final','current'),('final','filter')]:
            def rx(path):return next(r for r in read(s+'_receiver') if r['scope']==scope and r['arch']==a and r['process']==path)
            r,t=rx(method),rx('track')
            out.append([family(a),s,'fixed' if method=='current' else 'regional',r['track_windows'],pct(r['track_match'],r['track_ref']),
                        pct(t['track_match'],t['track_ref']),pct(r['object_match'],r['object_ref']),pct(r['object_match'],r['object_pred']),pct(r['word_match'],r['word_ref'])])
    print(scope.replace('_',' ').title())
    table('Store|Run|Display|Windows|Display tracks|Smoothed tracks|Object recall|Precision|Text recall',out)""")
md("""### Does camera motion help the tracker?

The experiment estimates translation, rotation and zoom between consecutive decoded pictures. It uses 480 × 270 for this host-side estimate, then initializes forward and reverse Lucas–Kanade tracking at 1920 × 1080. Both tracker variants see exactly the same smoothed receiver pictures. Processing times exclude decoding, resizing and ground truth matching. The step times exclude initial corner extraction. Background processing can affect short timings.""")
md("""Use the standard smoothed branch for the primary tracking count. The interactive radar uses the motion-assisted variant for its two adaptive tracking series so that it can compare both trackers. The following table keeps the estimates separate.""")
run("""for s in runs:
    data=read(s+'_tracking')
    assert all(r['steps']==r['windows']*10 and r['motion']-r['plain']==r['change'] for r in data)
    tablefields(s.title(),('Store|Scope|Source tracks|Standard|With motion|Gain|Motion steps used|Steps|Corners p95 ms|Standard step p95 ms|Assisted step p95 ms',
        'arch scope track_ref plain motion change accepted steps plain_corners_ms plain_p95_ms motion_p95_ms'),data)""")
md("""## 5 · Implementation and memory traffic

Both designs have a 250 MHz DMA interface and an 83⅓ MHz codec. The signoff checks cover routing, design rules, grade 9 hot and cold setup and fast hold. The two independent decoders, dav1d and libaom, must agree. Their reconstructed references are checked against each hardware LAST signature including padding up to 896 × 512. Signed images are listed first, then all attempted placements.""")
md("""Each block in the [utilization diagram](utilization.pdf) uses the same area per mapped LUT4 across the two designs. RAM and register bars use their own device capacities. The [hierarchy manifest](utilization.json) gives each group's contribution in LUT4s, slice registers, EBRs and LRAMs. The [signal path overview](architecture.pdf) includes transfer sizes and timing.""")
run("""picture('utilization-print.png')
manifest=read('utilization')
for row in read('final_hardware'):
    arch=row['arch']
    usage=manifest[arch]
    assert usage['route']==row['route']
    assert usage['use']==[int(row[k]) for k in ('LUT4','FF','EBR','LRAM')]
    assert usage['use']==[sum(c) for c in zip(*usage['blocks'].values())]
    if not portable:
        for f,h in usage['sources'].items(): assert sha(source/f)==h
table('Functional group|F LUT4|H LUT4|F EBR|H EBR',
      [[k]+[manifest[a]['blocks'][k][i] for i in (0,2) for a in 'FH'] for k in manifest['F']['blocks']])
devices=[(s,r) for s in runs for r in read(s+'_hardware')]
for s,r in devices:
    path=source/r['route']
    assert sha(path/'drc.log')==r['drc']
    assert (path/'SHA256SUMS').read_text().split()==[r['bitstream'],'routed.bit']
    checked=json.loads((path/'audit.json').read_text())
    assert not checked['issues']
    route=checked['route']
    assert route['hashes']['routed.bit']==r['bitstream'] and route['hashes']['routed.twr']==r['report']
    for corner,data in route.get('timing',route)['corners'].items():
        assert data['worst']['slack_ns']==r[corner+'_ns']>=0
    if not portable:
        assert sha(path/'routed.bit')==r['bitstream']
        assert sha(path/'routed.twr')==r['report']
if portable:print('Archive mode checks the signed image digests, timing audits and DRC logs. The full workspace also checks each bitstream and raw timing report.')
table('Run|LUT4|FF|EBR|LRAM|18×18|Hot setup ns|Cold setup ns|Hold ns',
     [[r['route'],r['LUT4'],r['FF'],r['EBR'],r['LRAM'],r['MULT18'],r['setup_hot_ns'],r['setup_cold_ns'],r['hold_cold_ns']] for s,r in devices])
table('Architecture|Route|Status|Hot ns|Cold ns|Hold ns',[[family(r['arch']),r['run'],r['status'],r.get('setup_hot_ns'),r.get('setup_cold_ns'),r.get('hold_cold_ns')] for r in read('routes')])""")
md("""One packed reference uses 487,424 bytes. The logical reference bandwidth counts each reconstructed write and one prior read per inter frame. LPDDR4 also incurs a verification read per picture. The table gives payload volume per second of 30 Hz source video. Controller overhead and physical bus utilization are outside this accounting. F has no external reference traffic. The host-to-card DMA input includes the tile layout and padding.""")
run("""data=[]
for name,r in series('full_suite'):
    expect=(r['packets']+r['inter'])*487424*30/r['packets']/1e6
    assert abs(r['logical_MBps']-expect)<1e-6
    assert abs(r['axi_MBps']-(expect+487424*30/1e6 if r['arch']=='H' else 0))<1e-6
    data.append([name,1150976*30/1e6,r['logical_MBps'],r['axi_MBps'],r['axi_MBps']*r['receipt_fps']/30])
table('Design|Input MB/s|Logical LAST MB/s|External AXI MB/s|AXI at completion rate MB/s',data)""")
md("""### Matched inputs and volatile sessions

The two designs must agree on source, native and conditioned frame hashes and the keyframe schedule for each matched run. A new inter difference is counted only when the preceding 128-bit LAST checks agree. Both load and restore receipts are verified. Runs can overlap CPU scoring or place and route on other cores. Small timing differences cannot isolate the effect of memory technology.""")
run("""for s in runs:
    matches=read(s+'_matched')
    def count(k):return sum(r[k]for r in matches)
    assert count('pictures')==14850 and count('keys')==choose(s,'full_suite','F')['keys']
    table('Run|Pictures|Keys|Keys differing|AQ differing|New inter differences|Length differences|Identical files',
          [[s,count('pictures'),count('keys'),count('different_keys'),count('different_aq'),count('inter_mismatch_after_equal_last'),
          count('different_lengths'),sum(r['same_OBU'] for r in matches)]])
loads=read('receipts')
for r in loads:
    d=Path('../logs')/r['session']
    assert r['streams']==r['removed_streams']
    for k in ('trial','rollback'):
        p=d/(k+'-receipt.json')
        assert sha(p)==r[k]
        j=json.loads(p.read_text())
        assert j['load_verified'] and not j['flash_programmed'] and j['exit']==0
        if k=='trial':assert j['sha256']==r['image']
    assert sha(d/'restore.log' if portable else source/'evidence'/('restore-'+r['experiment']+'.log'))==r['postcheck']
tablefields('Programming and cleanup',('Experiment|Image|Streams|Pictures|Keys|AV1 bytes|Removed streams',
     'experiment route streams frames keys av1_bytes removed_streams'),loads)
print('Bench total',sum(r['frames'] for r in loads),'pictures in',len(loads),'SRAM sessions')""")
md("""## 6 · How the sender was chosen

Sol and Terra tested outer-block pressure in independent RTL simulations. At AQ 15 the central allocation stays at 12,288 units per block, and the outer step falls from 4,894 to 4,547 units. At AQ 9 the outer step falls from 6,023 to 5,728. Units are 1/4096 byte. The selector switches to AQ 9 after 16 recent packets averaging below 1,800 bytes. A keyframe or eight packets averaging above 2,450 bytes restore AQ 15. Simulated timings and quality on short prefixes do not measure the full hardware path.""")
run("""sol=rows('../sol/results/paired')
terra=rows('../terra/results/paired')
table('Sol • on-chip RTL|Pictures|VMAF|NEG|SSIM|kb/s|Peak B|Peak 30 B|Tracks',
      [[r['label'],int(r['pictures']),*[float(r[k])for k in ('vmaf','neg','float_ssim','kbps')],int(r['max_bytes']),int(r['max_window']),r['track_match'] or None]for r in sol])
table('Terra • LPDDR4 RTL|Pictures|VMAF|NEG|SSIM|kb/s|Peak B|Peak 30 B|Tracks',
      [[r['filter'],int(r['pictures']),*[float(r[k])for k in ('vmaf','neg','float_ssim','kbps')],int(r['peak_packet']),int(r['peak_30']),r['track_match'] or None]for r in terra if int(r['prefix'])==60])""")
md("""### Matched sender screens on the board

At 30 Hz a periodic limit of 45, 60 or 90 pictures allows 1.5, 2 or 3 seconds between keys. The first picture and automatic scene cuts also force a key. Profile a retains the previous front end. Profile j adapts sharpening to motion and corner structure. Profiles b and d raise the edge boost by two or four. Each row uses 270 pictures from each of two flights. Screening tracks are from a single window per clip. They are a weak selection signal. Original-image deadline scores reflect the sender's queue, so the table also includes quality before holding.""")
run("""for stem in ('sweep','tune'):
    out=sorted(read(stem+'_summary'),key=lambda r:(r['arch'],r['entry']))
    assert all(r['packets']==540 for r in out)
    print('Control images' if stem=='sweep' else 'Revised images')
    table('Store|Profile|Keys|VMAF|NEG|SSIM|VMAF 50|Late|Tracks|kb/s|Peak 30 B',
          [[r['arch'],r['entry'][-3:],r['keys'],r['held_vmaf'],r['held_neg'],r['held_ssim'],r['d50_vmaf'],r['late'],pct(r['track_match'],r['track_ref']),r['kbps'],r['max_rolling_bytes']]for r in out])""")
md(Path('selection.md').read_text().replace('# Sender selection','### Sender selection'))
md("""### Additional complete flight tests

These diagnostic tests were added after observing the on-chip flight result. They use the same two flights and the same receivers. They do not change the preselected 16-file results. The later segments here are exploratory. Compare control 90a with revised 90a for the FPGA budget, 90a with 45a for cadence, 45a with 45j for the motion-aware front end and 60a with 60d for stronger sharpening. Each row covers both flights. The bitrate and key counts always cover both entire files.""")
run("""for scope in ('holdout_flight','full_flight'):
    print(scope.replace('_',' ').title(),'• regional receiver')
    vals=sorted((r for r in read('flight_comparison') if r['process']=='filter' and r['scope']==scope),key=lambda r:(r['arch'],r['entry'],r['run']))
    assert len(vals)==12
    table('Store|Run|Profile|kb/s|Keys|VMAF before hold|Display VMAF|NEG|SSIM|Tracks|p95 ms|Late',
       [[r['arch'],r['run'],r['entry'][-3:],r['source_kbps'],r['keys'],r['vmaf'],r['d50_vmaf'],r['d50_neg'],r['d50_ssim'],pct(r['plain_tracks'],r['track_targets']),r['delay_p95'],r['late']]for r in vals])""")
md("""### Late bursts on the revised images

Each row groups consecutive late pictures before filtering. The first frame index starts at zero. Start lag, DMA and gate wait are measured on the first delayed picture. The maximum delay also includes modeled serialization. A late first completion can affect several subsequent arrivals even after processing returns to normal. These observations show the cost of variability in the measured pipeline. They cannot assign a cause to the filter or to a particular memory technology.""")
run("""tablefields('Screen and diagnostic runs',('Test|Profile|Clip|First|Late|Start lag ms|DMA ms|Typical DMA ms|Gate ms|Max delay ms',
    'experiment profile scene first pictures start_lag_ms dma_ms clip_dma_median_ms gate_ms max_delay_ms'),read('bursts'))""")
md("""### Receiver calibration

Astra compared the fixed and regional postfilters on the two on-chip control prefixes. The vector and scalar regional implementations agreed on all 540 decoded calibration pictures and 37 generated patterns. These calibration measurements use the original FPGA allocation, so late frames are possible.""")
run("""table('Flight|Receiver|VMAF 50|NEG 50|SSIM 50|Service p95 ms|Late',
      [[r['scene'],r['method'],*[float(r[k])for k in ('d50_vmaf','d50_neg','d50_ssim','receiver_p95_ms')],int(r['late'])]for r in rows('../astra/paired')if r['method']in('current','filter')])""")
md("""## 7 · Why 480p30?

These historical size screens used the first 30 source ticks from each of 16 files, totaling 480 ticks per setting. The all-key and stationary-reference designs predate the current motion search. Only 480p30 has been rerun with these new FPGA images. Historical frame rate results also use the earlier all-key encoder. A 15 fps source leaves 66.7 ms between new pictures.""")
run("""earlier=rows(str(source/'E/results/profiles'))
types={'A':'All-key','K':'LPDDR4 • center','J':'Internal • center','H':'LPDDR4 • motion','F':'Internal • motion'}
past=[r for r in earlier if r['group'] in ('board','boardK','boardJ','boardF','boardH') and r['arch'] in types and int(r['fps'])==30]
assert all(int(r['frames'])==480 for r in past)
table('Historical encoder|Height|kb/s|VMAF 50 ms|Flight VMAF 50 ms|Late out of 480',
    [[types[r['arch']],int(r['height']),float(r['kbps']),float(r['d50_vmaf']),float(r['pov_d50']),int(r['d50_late'])] for r in sorted(past,key=lambda r:(int(r['height']),r['arch']))])
cadence=[r for r in rows(str(source/'reports/profiles')) if r['group']=='board' and r['arch']=='A' and r['height']=='480']
table('Historical all-key 480p|Picture interval ms|kb/s|VMAF 50 ms|SSIM 50 ms',
    [[r['fps']+' fps',1000/int(r['fps']),float(r['kbps']),float(r['d50_vmaf']),float(r['d50_ssim'])] for r in cadence])""")
md("""### Scaling the link and memory

The table projects the video rate that would keep the 480p30 payload density of 0.06375 bits per visible pixel. The time column sends those nominal packets over the original 784 kb/s payload link. Durations over 33.33 ms imply a growing queue at 30 fps. LAST is one packed reference. H uses two slots. The external traffic column assumes every picture is inter, with verification readback. These are planning estimates. The 16-file measured quality tables above remain specific to the actual encoders and input sizes.""")
run("""density=rows('density')
memory=rows('memory')
assert [int(r['height'])for r in density]==[360,480,540,720,1080]
assert int(memory[1]['LAST_B'])==487424
for d,m in zip(density,memory):
    assert d['height']==m['height']
    assert abs(float(d['net_equal_visible_kbps'])-784*int(d['visible_pixels'])/409920)<1e-6
    assert int(m['LAST_B'])==272*int(d['blocks'])
table('Height|Gross kb/s|AV1 kb/s|ms on fixed link|One LAST KiB|H inter AXI MB/s',
      [[d['height'],float(d['gross_equal_visible_kbps']),float(d['net_equal_visible_kbps']),float(d['net_equal_visible_kbps'])/784*1000/30,float(m['LAST_KiB']),float(m['axi_inter_MBps'])]for d,m in zip(density,memory)])""")
md("""### Memory during implementation

These figures are for the build host. Each signed FPGA's resource counts and on-board memory traffic appear in Section 5.""")
run("""log=Path('../logs/build-complete.txt').read_text().splitlines()
assert any('OOM kills 0' in s for s in log)
print(*log[:5],sep='\\n')""")
md("""## 8 · Camera coverage

The CrossLinkU camera was absent during this round. The two live captures used F/mix9 and H/mix3, which predate the revised encoders. Each had a different capture. A 1920 × 1080 YUYV source was converted to the encoder input size on the host. Gaps count missing camera sequence numbers. These tests cannot establish camera latency for the new bitstreams.""")
run("""table('Previous camera run|Frames|Camera gaps|Skips|Drops|FPS|kb/s|VMAF 50 ms|SSIM 50 ms|Delivery p95 ms',
      [[{'F':'On-chip mix9','H':'LPDDR4 mix3'}[r['arch']],r['packets'],r['camera_gaps'],r['encode_skips'],r['decoder_drops'],r['receipt_fps'],r['kbps'],r['d50_vmaf'],r['d50_ssim'],r['delay_p95']] for r in read('previous_camera')])""")
md("""## Evidence and replay

[Interactive radars](radar.html) · [Decision](decision.md) · [Comparison](comparison.csv) · [Trial targets](targets.csv) · [Clip results](final_scenes.csv) · [Receiver](final_receiver.csv) · [Tracking](final_tracking.csv) · [Link sensitivity](capacity.csv) · [Hardware](final_hardware.csv) · [Timing attempts](routes.csv) · [Programming receipts](receipts.csv) · [Sessions](final_sessions.csv) · [Architecture](architecture.pdf)

The executed notebook checks the saved numerical evidence, including each record's checksums. The archive contains measurements, programming receipts and diagrams. Re-encoding requires a physical board and the original source library. No raw pictures or encoded streams are retained in this study.""")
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
body=body.replace('<title>Notebook</title>','<title>Transcodium AV1 • Pilot study at 784 kb/s payload</title>')
body=body.replace('</head>','''<style>
body.jp-Notebook{max-width:1300px;margin:auto;padding:14px 20px 64px}
body .jp-RenderedHTMLCommon{line-height:1.6}body .jp-RenderedHTMLCommon p{max-width:102ch}
body .jp-RenderedHTMLCommon h2{border-top:1px solid #bad1dc;padding-top:24px}
body img{border-radius:10px}body .jp-RenderedHTMLCommon th{color:#fff!important;background:#14314b!important;padding:9px 11px}
body .jp-RenderedHTMLCommon h1{font-size:2.45em;letter-spacing:-.035em;font-weight:650}
body .jp-RenderedHTMLCommon a{color:#00736d}</style></head>''')
Path('report.html').write_text(body)
print('PASS',sum(c.cell_type=='code' for c in doc.cells),'executed cells')
