"""Execute the evidence notebook in-place and export an offline HTML copy."""
from pathlib import Path
import os, re, json, sys
import nbformat as nb
from nbclient import NotebookClient
from nbconvert import HTMLExporter
OUT=Path(__file__).resolve().parents[1]/'results'
os.chdir(OUT)
cells=[]
def md(text):cells.append(nb.v4.new_markdown_cell(text.strip()))
def run(text):cells.append(nb.v4.new_code_cell(text.strip()))
def file(name):return json.loads(Path(name).read_text())
def chart(name):
    if Path(name).exists():run("figure("+repr(name)+")")
def clip(name):
    if Path(name+'.jpg').exists():run("play("+repr(name)+")")

md("""# Piloting at 800 kb/s
**AV1 on the Lattice CertusPro-NX** &nbsp; / &nbsp; Transcodium &nbsp; / &nbsp; LFCPNX-100-9LFG672I

Two independent reference stores under the same 30 Hz test. Scores use the full 1920 × 1080 source clock and a 50 ms display deadline. Separate tables record physical FPGA runs, live captures and cycle simulations.""")
if Path('decision.md').exists():md(Path('decision.md').read_text())
if Path('flight-AV1.zip').exists():
    md("""[Original flight AV1 streams and frame traces](flight-AV1.zip) include Bando and Freestyle Peak from both 480p motion encoders. The archive contains the unmodified packets, playback instructions, image digests and keyframe positions.""")
run('''from pathlib import Path
from IPython.display import HTML, Image, display
import html, json, statistics as st, hashlib, base64, csv
def read(name):return json.loads(Path(name).read_text())
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def figure(path):display(Image(filename=str(path),width=1140))
def play(name):
    p=Path(name+'-preview.mp4')
    if p.is_file():
        data=base64.b64encode(p.read_bytes()).decode('ascii')
        display(HTML(f'<video controls muted playsinline preload="none" style="width:100%;background:#0d2032;border-radius:10px" poster="data:image/jpeg;base64,{base64.b64encode(Path(name+".jpg").read_bytes()).decode()}"><source src="data:video/mp4;base64,{data}" type="video/mp4"></video>'))
    else:figure(name+'.jpg')
def table(labels, rows):
    headers=labels.split('|')
    def fmt(x):
        if x is None:return '—'
        if type(x)==float:return f'{x:,.3f}'
        if type(x)==int:return f'{x:,}'
        return html.escape(str(x))
    def single(row,head=False):
        assert len(row)==len(headers)
        t='th' if head else 'td'
        return '<tr>'+''.join(f'<{t} style="padding:8px 10px;white-space:nowrap;text-align:{"left" if j==0 else "right"};{"color:white;background:#173448" if head else ""}">{fmt(x)}</{t}>' for j,x in enumerate(row))+'</tr>'
    rows=list(rows)
    if rows:display(HTML('<div style="overflow-x:auto"><table style="font-size:13px;width:100%;font-variant-numeric:tabular-nums"><thead>'+single(headers,True)+'</thead><tbody>'+''.join(single(r) for r in rows)+'</tbody></table></div>'))
def cases(q):return [v for v in scenes if v['group']==q['group'] and v['height']==q['height'] and v['scene']!='cam']
def desc(q):
    mode={'boardF-tuned-full':'F9','boardF-refresh-full':'F9/90 + cuts','boardJ-refresh-full':'J90 under load','boardJ-retest-full':'J90 repeat','boardE-refresh-full':'E90 under load','boardE-retest-full':'E90 repeat','boardE-gop60':'E60','boardE-gop90':'E90'}.get(q.get('group'),q['arch'])
    mode={'boardH-tuned-full':'H9','boardH-refresh-full':'H9/90 + cuts',
          'boardK-refresh-full':'K90 + cuts'}.get(q.get('group'),mode)
    return mode+'  '+str(q['height'])+'p'
def two(x):return None if x is None else f'{x:.2f}'
def ratio(a,b):return f'{a}/{b}  ({100*a/b:.1f}%)' if b else '—'
def quality(rows):
    table('Design|Pics|kb/s|VMAF|SSIM|VMAF 50|SSIM 50|POV 50|Ready p95|Link p95|Late|Over 1 s',
        [[desc(q),q['frames'],two(q['kbps']),two(q['held_vmaf']),q['held_ssim'],two(q['d50_vmaf']),q['d50_ssim'],two(q['pov_d50']),two(q['p95_ms']),two(q['delay_p95']),q['d50_late'],q['window_fail']] for q in rows])
def tasks(rows):
    def cell(q,s):return ratio(q['d50_'+s+'_match'],q['d50_'+s+'_ref'])
    table('Design|Feature tracks|Objects|OCR words|Article words|Track windows|Object frames|OCR frames',
        [[desc(q),cell(q,'track'),cell(q,'object'),cell(q,'word'),cell(q,'article'),q['d50_track_windows'],q['d50_object_frames'],q['d50_ocr_frames']] for q in rows])
profiles=read('profiles.json')
scenes=read('scenes.json')
physical=[q for q in profiles if q['group']=='board'+q['arch']]
full=[q for q in profiles if q['group'].endswith('-full')]
extended=[q for q in profiles if q['group'].endswith('-extended')]
models=[q for q in profiles if q['group'].startswith('rtl') and q['group']!='rtlG' and '-mv' not in q['group']]
cameras=read('camera.json')
impl=read('implementation.json')
for q in profiles:
    rows=cases(q)
    assert len(rows)==16 and len(set(r['scene'] for r in rows))==16
    assert abs(st.mean(r['d50_vmaf'] for r in rows)-q['d50_vmaf'])<1e-8
    assert q['coded']==sum(v['decoded']+v['decoder_drops'] for v in rows)
print(len(profiles),'complete profiles × 16 videos. Camera runs are separate.')''')
md("""## 1 What ran on the device

E and J store a reconstructed picture inside the FPGA. F also searches nine block positions. G and K move the picture to the soldered LPDDR4. H adds the same motion search there. J extends center prediction to 540p. K accepts all five requested sizes. A is the historical all-key encoder. C and D are earlier on-chip implementations with a single LAST reference. All new variants use native host-supplied I420. The FPGA pads edge blocks and has no downscaler. No host memory supplies prediction samples.

The two panels below show the matched 480p30 paths. A keyframe refreshes the state at startup and every 30 committed pictures. Most pictures use the previous reconstruction. On the controlled repair test, receiver feedback can force a new key. An AV1 block with no residual can use skip syntax. Its prediction still supplies a decoded block. The search uses integer luma offsets of −16, 0 and +16 along both axes, suppresses invalid candidates and favors the center on ties. See the [AV1 specification](https://aomediacodec.github.io/av1-spec/av1-spec.pdf) for reference and motion-vector syntax.""")
run("""table('Image|Reference|Search|Physical replays|Live input|Verified volatile load',
      [[a,'Internal' if a in 'EFJ' else 'LPDDR4','9 positions' if a in 'FH' else 'Center',
        ', '.join(str(q['height'])+'p' for q in physical if q['arch']==a) or '—',
        ', '.join(str(q['height'])+'p' for q in cameras if q['arch']==a) or '—',
        'Yes' if any(q['arch']==a and q['load_verified'] for q in read('sessions.json')) else 'No'] for a in 'EJFGKH'])""")
chart('../figures/onchip.png')
chart('../figures/lpddr4.png')
md("""The on-chip path consumes old samples before overwriting their addresses. The motion stripe protects rows that are still needed. The LPDDR4 design alternates between two slots, retains only one prediction reference, checks every written burst by readback and commits the replacement before releasing the packet. A failed command invalidates the generation and requires a clean restart.

## 2 Physical replay

Each row pools latency percentiles over frames and averages quality and bitrate equally over the 16 clips. POV 50 covers the first four piloting videos. **Ready** measures submission through host receipt. **Link** adds modeled queueing and serializes each complete AV1 packet in order at exactly 800,000 bits/s. Both times are in milliseconds. The display holds its latest available picture if the current one misses the deadline. A blank at startup scores zero. The model excludes camera exposure, air-link overhead, decoding and display scanout. The column *Over 1 s* counts rolling windows above 100,000 bytes.

### Full non-looping clips""")
run("""quality(full)
tasks(full)""")
md("""### Two flight scenes and two other POV scenes

The existing POV group includes a mountain drive and a roller coaster. For piloting, the table separates Bando and Freestyle Peak. These two clips carry 2,250 pictures per build. With only two flight scenes the ordering is descriptive. The selector sweep used the first second of both clips.""")
run("""def flight(p):
    rows=sorted(cases(p),key=lambda r:r['scene'])[:4]
    assert [r['scene'] for r in rows]==['01','02','03','04'] and sum(r['frames'] for r in rows[:2])==2250
    avg=lambda field:st.mean(r[field] for r in rows[:2])
    return [desc(p),*[two(r['d50_vmaf']) for r in rows],two(avg('d50_vmaf')),avg('d50_ssim'),two(avg('kbps')),sum(r['d50_late'] for r in rows[:2])]
table('Profile|Bando|Freestyle Peak|Mountain Drive|Millennium Force|Flight VMAF 50|Flight SSIM 50|Flight kb/s|Flight late',map(flight,full))""")
md("""### How much of 50 ms remains

The left columns use complete FPGA packets and the ideal link. The two additional columns count deadline misses with 3 or 5 ms of extra fixed delay. The final columns model a separate case where each packet incurs 5% extra bytes on the same 800 kb/s link. This is a sensitivity test. No specific radio, receiver, sensor or display is assumed. A positive p95 margin is the time available at that percentile before the 50 ms deadline.""")
run("""margin=read('margin.json')
def sensitivity(p):
    m=[v for v in margin if (v['group'],v['height'])==(p['group'],p['height'])]
    assert [v['overhead_pct'] for v in m]==[0,3,5]
    v,w=m[0],m[-1]
    return [desc(p),two(v['p95_ms']),two(v['p99_ms']),two(v['margin_p95_ms']),v['late'],v['late_plus_3ms'],v['late_plus_5ms'],w['late'],w['excess_windows']]
table('Design|Link p95|Link p99|Margin p95|Late|Late +3 ms|Late +5 ms|Late +5% bytes|Windows over +5%',
    [sensitivity(p) for p in full if p['arch'] in 'EFGHJK'])""")
if Path('ten-window-totals.json').exists():
    md("""### Ten windows per video
A second pass on the complete recordings samples ten eleven-frame windows distributed from start to finish. They start at offsets 0, 3, …, 27 from the 30-picture grid. E90 uses the same samples even when its keys occur elsewhere. This reduces dependence on a single midpoint and includes motion across refresh boundaries. The phase table also changes the sampled content, so it cannot isolate the causal effect of time since refresh.""")
    run("""def preservation(q):
    return [ratio(q[field+'_match'],q[field+'_ref']) for field in ('track','object','word')]
scan=read('ten-window-totals.json')
assert all(q['track_windows']==q['object_frames']==q['ocr_frames']==160 for q in scan)
table('Design|Windows|Tracks retained|Objects retained|Words retained',
    [[desc(q),q['track_windows'],*preservation(q)] for q in scan])
def flight_tasks(q):
    r=[v for v in windows if (v['arch'],v['height'])==(q['arch'],q['height']) and v['scene'] in ('01','02')]
    assert len(r)==20
    v={k:sum(i[k] for i in r) for k in ('track_match','track_ref','object_match','object_ref','word_match','word_ref')}
    return [desc(q),len(r),*preservation(v)]
windows=read('ten-window-runs.json')
table('Two flight videos|Windows|Tracks retained|Objects retained|Words retained',[flight_tasks(q) for q in scan])
table('E at 480p|Windows|Tracks retained|Objects retained|Words retained',
    [[f"+{q['phase']} frames",q['track_windows'],*preservation(q)] for q in read('ten-window-phases.json') if q['arch']=='E'])""")
chart('reference.png')
chart('finalists.png')
chart('cadence.png')
chart('tuning.png')
chart('stores.png')
chart('impact.png')
if Path('stores-480.mp4').exists():
    clip('stores-480-02')
    md("""[Matched 480p hardware comparison](stores-480.mp4) shows the same source frames on F and H. Both use nine-position search at gain code 9 and request a key by picture 90 or on a detected cut. Each display follows its own measured timing and ideal 800 kb/s link.""")
chart('keyframes.png')
if Path('piloting.mp4').exists():
    clip('piloting-01')
    md("""[Watch the piloting comparison](piloting.mp4). The first five seconds of each of the four POV clips show the original, tuned 480p motion and 540p center prediction. Both schedules use adaptive refresh. Rates in the headings cover the displayed excerpts. Packet timestamps and frame holds come from the original AV1 traces. Only the viewing copy uses H.264.""")
if Path('phase.json').exists():
    run("""phases=read('phase.json')
table('Profile at offset 0|Pictures|Keys|Late|Bytes|VMAF 50|SSIM 50|VMAF 50 at +15',
    [[x['design'],x['frames'],x['key'],x['late'],two(x['bytes']),two(x['d50_vmaf']),x['d50_ssim'],
      two(next(y['d50_vmaf'] for y in phases if y['design']==x['design'] and y['subset']=='All' and y['offset']==15))] for x in phases if x['offset']==0 and x['subset']=='All'])""")
md("""### First second of each clip
All 16 sources start at the same first frame. A one-second sequence includes one startup key. Every group below uses the same presentation timeline. For comparison, A spends its entire bit allowance on independent pictures.""")
run("""legacy=[q for q in profiles if q['arch']=='A']
quality(legacy)
quality(physical)
table('Native compression|Width|Height|Native VMAF|Native SSIM|Late 33 ms|Late 50 ms|Late 67 ms',
     [[desc(q),cases(q)[0]['width'],q['height'],two(q['native_vmaf']),q['native_ssim'],q['d33_late'],q['d50_late'],q['d67_late']] for q in physical if 'native_vmaf' in q])
tasks(physical)""")
chart('onchip.png')
if any(v['arch'] in 'GHK' and v['group']=='board'+v['arch'] for v in file('profiles.json')):chart('architecture.png')
chart('internal-sizes.png')
if Path('sizes-EJ.mp4').exists():
    clip('sizes-EJ-01')
    md("""[480p and 540p replay](sizes-EJ.mp4) starts with the four POV scenes, then plays the remaining twelve clips for a second each.""")
chart('external-sizes.png')
chart('external-pilot.png')
md("""### Three-second windows
These 90-picture runs start at frame 405. They include three normal refreshes. Comparing only the first second can change the apparent ordering of the designs.""")
run("""quality(extended)
tasks(extended)""")
clip('pov-E-01')
md("""The flight playback shows the source and the two internal E sizes using the 50 ms display schedule. The review video uses H.264 for browser compatibility. Scoring uses the original hardware AV1 packets. The full four-clip playback is in [pov-E.mp4](pov-E.mp4).""")
if Path('motion-EF.mp4').exists():
    clip('motion-EF-01')
    md("""[Center versus nine-position motion](motion-EF.mp4) compares the same four POV scenes with three seconds of each stream.""")
for a in 'GHK':
    if Path('memory-'+a+'-01.jpg').exists():
        clip('memory-'+a+'-01')
        md(f"[On-chip and LPDDR4 {a}](memory-{a}.mp4) shows all 16 matched scenes.")
md("""### Hardware throughput and input traffic

Replay rate is the unpaced throughput of a complete recorded submission sequence. The presented stream uses a 30 Hz clock. H2C and C2H report the padded DMA payload at playback cadence. Host CPU is the submitting thread's mean CPU time per picture, including packing and syscall work. It excludes blocked time and scoring. Reference bytes never cross PCIe on the new paths.""")
run("""table('Design|Replay fps|Output fps|Ready p50|Ready p95|Link p50|Link p95|Late|Repeated|Dropped|CPU ms|H2C MB/s|C2H MB/s',
    [[desc(q) + (' full' if q in full else ''),two(q['throughput_fps']),q['encoded_fps'],two(q['p50_ms']),two(q['p95_ms']),two(q['delay_p50']),two(q['delay_p95']),q['d50_late'],q['d50_repeats'],q['decoder_drops'],q.get('cpu_ms'),q['h2c_MBps'],q['c2h_MBps']] for q in full+physical])
polls=[v for v in scenes if 'snapshot_ms' in v]
if polls:
    print("Telemetry runs after packet receipt. Replay throughput includes it. Ready and CPU time end before the snapshot.")
    table('Group|Size|Mean snapshot ms|Max scene p95 ms',
        [[q['group'],q['height'],q['snapshot_ms'],max(v['snapshot_p95_ms'] for v in cases(q))] for q in full+physical if 'snapshot_ms' in q])""")
md("""## 3 Live camera

Each new trial records 960 complete 1080p camera inputs from CrossLinkU. The host supplies the selected native format to the FPGA. Timing starts at host dequeue. A USB sequence gap occurs before encoding. A skip occurs when a complete captured input is superseded before submission. Only captured samples have ground truth for quality. The camera scene and background build activity can vary, so use the replay table for controlled architecture comparisons.""")
run("""table('Design|Runs|Input|Coded|USB gaps|Skips|Decoder drops|FPS|kb/s|Peak kb/s|Ready p95|Link p95|Late',
      [[desc(v),v['runs'],v['frames'],v['coded'],v['gaps'],v['skips'],v['decoder_drops'],two(v['wall_fps']),two(v['kbps']),two(v['peak_kbps']),two(v['ready_ms']),two(v['wire_ms']),v['late']] for v in cameras])
table('Design|VMAF|SSIM|VMAF 50|SSIM 50|Tracks|Objects|Words|Over 1 s',
      [[desc(v),two(v['vmaf']),v['ssim'],two(v['d50_vmaf']),v['d50_ssim'],*[ratio(v[k+'_match'],v[k+'_ref']) for k in ('track','object','word')],v['over']] for v in cameras])""")
md("""### Earlier all-key camera control

The archived A trials cover 90 input pictures per size on this board. This option can run without LPDDR4 at 720p and 1080p because every picture is independent. The on-chip LAST designs run through 540p. Camera content and recording lengths differ across sessions.""")
run("""table('Design|Input|Coded|USB gaps|Skips|Decoder drops|FPS|kb/s|Ready p95|Link p95|Late|VMAF 50|SSIM 50|Tracks|Objects|Words',
    [[desc(v),v['frames'],v['coded'],v['gaps'],v['encode_skips'],v['decoder_drops'],two(v['actual_fps']),two(v['kbps']),
      two(v['p95_ms']),two(v['delay_p95']),v['d50_late'],two(v['d50_vmaf']),v['d50_ssim'],
      *[ratio(v['d50_'+k+'_match'],v['d50_'+k+'_ref']) for k in ('track','object','word')]] for v in read('all-key-camera.json')])""")
md("""### Recorded on-chip and LPDDR4 examples""")
clip('camera-E')
if Path('cameras.mp4').exists():
    clip('cameras')
    md("""[Two live recordings](cameras.mp4) show the original camera and 50 ms display side by side. The upper row uses on-chip memory and the lower row uses LPDDR4. The camera ran at different times. Each row follows its own input and packet timestamps. The duration shown in the header includes modeled link delay.""")
if any(q['arch']=='J90' for q in file('camera.json')):
    md("""E90 and J90 ran during concurrent memory-mapped scoring and four placements. Their USB losses and host delays are included. The separate repeats use the same images and decision code with offline video scoring idle. These are different live scenes. Only matching replays allow paired image-quality comparisons.""")
md("""[Full recorded camera comparison](camera-E.mp4) with measured per-frame timing and modeled link arrival. A low-detail live scene can use far fewer bits than a flight sequence.""")
md("""## 4 Cycle-level comparison

The next tables use complete RTL requester runs in Verilator. The LPDDR4 model injects AXI stalls and checks generations, burst ordering, writes and verification reads. Its 83⅓ MHz AXI and codec clocks share the schedule of the physical target. PCIe and memory service are simulated here. The numbers cannot establish RAM training, live fps or physical timing closure.

Native VMAF and SSIM compare decoded active pixels with the native input, which isolates compression at one size. The other measurements compare on the 1080p presentation grid to account for loss of source detail. A low absolute VMAF calls for inspecting the examples and task metrics.""")
run("""quality(models)
table('Design|Native VMAF|Native SSIM|Service p50|Service p95|Link p50|Link p95|Late 33 ms|Late 50 ms|Late 67 ms|Repeated 50 ms',
    [[desc(q),two(q.get('native_vmaf')),q.get('native_ssim'),two(q['p50_ms']),two(q['p95_ms']),two(q['delay_p50']),two(q['delay_p95']),q['d33_late'],q['d50_late'],q['d67_late'],q['d50_repeats']] for q in models])
tasks(models)""")
chart('resolution.png')
chart('model.png')
md("""### Storage and search effects

Pair differences subtract the first run from the second on matching source frames. Fixed-size comparisons require equal native input hashes. The 480 → 540 rows use the same original frames with separately verified native inputs. *Identical* counts files with exactly matching compressed bytes out of 16. Timing-dependent byte feedback can change quantized coefficients in adaptive runs. Each run therefore gets an independent decoder check. The interval is a descriptive 95% percentile bootstrap over the 16 paired clip differences, using 20,000 draws with seed 800. *Δ ready* is the change in mean submission time. Comparisons stay within the same evidence type.""")
run("""pairs=read('paired.json')
table('Before|After|Size|Identical|Δ kb/s|Δ ready|Δ VMAF 50|95% interval|Δ SSIM 50|Δ POV 50|Wins',
     [[p['before'],p['after'],p['height'] if p['height']==p['after_height'] else '480 → 540',p['same_obus'],two(p['kbps']),p['service_ms'],p['d50_vmaf'],
      f"{p['d50_vmaf_low']:.3f} to {p['d50_vmaf_high']:.3f}",f"{p['d50_ssim']:+.4f}",p['d50_vmaf_pov'],p['d50_vmaf_wins']] for p in pairs])""")
md("""### Bandwidth

At 480p, 1,792 padded blocks each use 272 bytes for a 487,424-byte reconstruction. One key reduces the number of reads to 29 per 30 pictures. LPDDR4 adds a full readback for every written picture. AXI figures count the 32-byte data beats. They exclude DRAM commands, refresh, internal burst overhead and write responses. Logical on-chip numbers follow from geometry and key counts. AXI maxima report first-data latency in controller-interface cycles. Simulated stall cycles depend on the responder. They do not establish physical DRAM utilization.""")
if Path('commits.json').is_file():
    md("""The commit sequence starts at one on each volatile LPDDR4 load and continues across video and geometry changes. The audit checks each generation in submission order, including first-picture reads, write acknowledgments and verification volume. Each write also has an independent decoder reconstruction check. A failure of these checks would prevent the report from completing.""")
    run("""commits=read('commits.json')
assert all(q['written_bytes']==q['verified_bytes'] for q in commits)
table('Session|Runs|Pictures|Keys|Prior GB|Written GB|Verified GB|Responses|Max cycles',
    [[q['session'],q['captures'],q['pictures'],q['keys'],*[q[name+'_bytes']/1e9 for name in ('prior','written','verified')],q['responses'],q['max_first_cycles']] for q in commits])""")
if Path('regions.json').is_file():
    md("""### What reached the two LPDDR4 regions

The first second of each of the 16 K 1080p and H 480p recordings exercises both logical picture slots. Each decoded reconstruction is repacked in FPGA write order. *Changed bytes* counts payload positions that changed between successive updates of the same slot within a scene. *Distinguished pairs* counts pairs of 32-byte word addresses with different histories among writes used for prediction. *Across slots* counts offsets where consecutive writes into alternate slots differed.

These are data-diversity checks on video, with per-burst hardware readback and redundant decoder checks. A separate address-pattern BIST was not run. The encoder reads old pixels before overwriting them, so this interface cannot prove physical isolation of the slot-select address bit A22. Training and beat counters also cannot measure electrical timing margin.""")
    run("""regions=read('regions.json')
assert regions['status']=='PASS'
slots=[]
for a,r in regions['architectures'].items():
    assert r['scenes']==16 and r['pictures']==480
    opposite=r['opposite_slots_same_offset']['word_pairs']
    for slot in r['slots']:
        b=slot['within_scene_same_slot']['y_uv']
        w=slot['writes_followed_by_prediction_read']
        slots.append([a,r['height'],slot['base_hex'],slot['bytes_per_picture'],ratio(b['changed'],b['positions']),
                      ratio(w['distinguished_pairs'],w['all_word_pairs']),ratio(opposite['changed'],opposite['positions'])])
table('Image|Height|Slot base|Bytes|Changed bytes|Distinguished pairs|Across slots',slots)""")
run("""memory=read('memory.json')
bands=[]
for q in physical+full+models:
    if 'logical_ref_MBps' not in q:continue
    r=[v for v in memory if v['group']==q['group'] and v['height']==q['height'] and v['scene']!='cam']
    assert all(x['reference_pcie_bytes']==0 for x in cases(q))
    if r:assert len(r)==16
    bands.append([q['evidence'],desc(q)+(' full' if q in full else ''),q['logical_ref_MBps'],q.get('axi_MBps'),q.get('observed_axi_MBps'),0,
                  max((v['max_latency_cycles'] for v in r),default=None),
                  max((v['worst_frame_p99_cycles'] for v in r if v['model']),default=None),
                  sum(v['read_wait'] for v in r) if r else None,sum(v['stalls'] for v in r) if r else None])
table('Evidence|Design|Logical MB/s at 30|AXI MB/s at 30|AXI MB/s in replay|PCIe ref B|Max cycles|Worst prior p99|Read wait|Write wait',bands)
size=lambda w,h:((w+63)//64)*((h+63)//64)*16*272
table('Native input|One LAST in bytes|Two LPDDR4 slots used|Logical MB/s|Verified MB/s',
    [[f'{w} × {h}',size(w,h),2*size(w,h),size(w,h)*59/1e6,size(w,h)*89/1e6] for w,h in ((640,360),(854,480),(960,540),(1280,720),(1920,1080))])
assert size(1280,720)>7*65536+208*2304""")
md("""The device has 937,984 bytes of gross hard RAM before allocating the encoder and its FIFOs. Even the 720p reconstruction exceeds that total with the current representation. The historical A path accepts all five sizes because every picture is independent. A 720p or 1080p internal inter encoder would require a different reference representation.

## 5 Frame rate, recovery and motion cost

A previous physical C sweep used the same input windows with a 30 Hz presentation timeline. Lower frame rates skip input ticks deliberately and can increase transmission time per packet. This is a cadence control for the project. The new dual-memory runs stay at 30 Hz.""")
run("""table('Size|Coded fps|kb/s|Selected VMAF|Held VMAF|VMAF 50|POV 50|Link p95|Late|Planned skips',
[[v['height'],v['fps'],two(v['kbps']),two(v['selected_vmaf']),two(v['held_vmaf']),two(v['d50_vmaf']),two(v['pov_d50']),two(v['delay_p95']),v['d50_late'],v['planned_skips']] for v in read('rates.json')])""")
md("""### Real keyframe packets with injected erasures

The sender receives modeled loss feedback two ticks after picture 9. If repair picture 11 also disappears, the sender retries three ticks later. The offline receiver holds its last good picture, discards dependent packets and restarts a fresh decoder at the surviving key. Each decoded suffix must equal the original stream through frame 29, including coded padding, with both dav1d and libaom. This isolates recovery after whole-picture loss. It does not measure a radio feedback channel or include serialization in the reported hold times. A separate cut trial enables a causal scene-change detector.""")
run("""repair=[]
for image in 'EFH':
    p=Path('../../'+image+'/results/recovery.json')
    if not p.exists():continue
    recovery=read(p)
    assert len(recovery)==16 and all(r['keys']==[0,11,14] for r in recovery)
    repair.extend([[image,str(t['missing']),t['restart'],t['held'],two(t['ms']),sum(r['tests'][i]['exact'] for r in recovery),t['suffix_frames']] for i,t in enumerate(recovery[0]['tests'])])
table('Image|Erased frames|Independent key|Ticks held|Hold ms|Exact suffixes|Frames verified per suffix',repair)
table('Cut test|Keys, zero-based|kb/s|VMAF 50|Late',[[v['group'],v['keys'],v['kbps'],two(v['d50']),v['d50_late']] for v in read('refresh.json') if v['group'].endswith('-cut')])
quality([v for v in profiles if v['group'].endswith('-repair')])""")
if any(q['group']=='boardE-refresh-full' for q in file('profiles.json')):
    md("""### Longer key intervals

These independent hardware trials use identical FPGA logic, native inputs and the same per-frame rate limit. E60 and E90 have regular 60- and 90-picture intervals on the 90-picture test windows. E90 + cuts uses a 90-picture limit and a causal detector for the complete playbacks. The E90 camera run also enables cut detection. A longer interval increases the maximum unaided wait for a clean refresh after packet loss. The separate repair trial tests the feedback mechanism.""")
    md("""J90 uses the same refresh policy at 540p. F9 selects the motion gain code that scored highest on the four one-second POV windows. F9/90 combines it with adaptive refresh. All full runs include the short screening segments. These longer playbacks check persistence over time on the same clips and provide no independent held-out validation.

The two 480p adaptive policies chose exactly the same key positions in all 16 clips. J90 changed the placement in clips 01, 08, 10 and 15. The 30-picture runs keep key placement fixed across sizes. Use them to compare resolution alone.""")
    run("""def keys_for(g,a,h):
    return [read(Path('../../evidence')/g/f'{a}-{h}p30'/f'{i:02d}'/'encode.json')['keys'] for i in range(1,17)]
ek=keys_for('boardE-retest-full','E',480)
fk=keys_for('boardF-refresh-full','F',480)
jk=keys_for('boardJ-retest-full','J',540)
assert ek==fk and sum(map(len,ek))==184 and sum(map(len,jk))==185
assert [i for i,(x,y) in enumerate(zip(ek,jk),1) if x!=y]==[1,8,10,15]
for arch,h,expected in [('K',480,ek),('K',540,jk),('H',480,fk)]:
    group='board'+arch+'-refresh-full'
    if any(v['group']==group for v in profiles):
        assert keys_for(group,arch,h)==expected
        print(arch,h,'matches all',sum(map(len,expected)),'on-chip key positions')
sweep=[q for q in profiles if q['group'] in ('boardE-extended','boardE-gop60','boardE-gop90')]
quality(sweep)
tasks(sweep)
table('Complete files|Frames|Independent keys|Late 50 ms|Peak kb/s|VMAF 50|POV 50',
      [[desc(q),q['frames'],sum(v['keys'] for v in cases(q)),q['d50_late'],two(q['worst_kbps']),two(q['d50_vmaf']),two(q['pov_d50'])] for q in full if q['arch'] in 'EJFHK'])""")
    if Path('interval-E.mp4').exists():
        clip('interval-E-01')
        md("""[Playback with a 30-picture and a 90-picture key interval](interval-E.mp4) compares regular key schedules on the same motion.""")
md("""### Motion decisions and skip

The entropy replay below fixes the transmitted coefficient levels to isolate the benefit of skip. The translation study uses the previous reconstructed luma from hardware C. It minimizes sums of absolute differences and omits vector bits and entropy costs. A lower prediction error alone cannot establish a better encoded picture. Movement in FPV footage is rarely an exact multiple of 16 pixels.""")
if Path('../bench/mv/results/summary.csv').exists():
    md("""[Explore every block in all 16 one-second clips](motion.html). Select a clip, move the picture slider and hover over a block to compare the three encoders. The counts below come from inspecting hardware packets with libaom. They exclude fully padded blocks and use the number of visible inter blocks as the denominator. A zero vector uses the same position in LAST. A nonzero vector can use a predicted or newly coded displacement. Skipping omits the residual, so a skipped block can still move.""")
    chart('field.png')
    run("""with open('../bench/mv/results/summary.csv') as f:modes=list(csv.DictReader(f))
for r in modes:
    assert int(r['blocks'])==int(r['key_blocks'])+int(r['last_blocks'])
    assert int(r['last_blocks'])==int(r['zero_mv_blocks'])+int(r['nonzero_mv_blocks'])
    assert int(r['nonzero_mv_blocks'])==int(r['newmv_blocks'])+int(r['nearestmv_blocks'])
table('Group|Source|Size|Pictures|Keys|Visible inter|Displaced|MV %|POV MV %|Skip %',
    [[r['group'],r['source'],r['height'],int(r['frames']),int(r['keys']),int(r['visible_last_blocks']),int(r['visible_nonzero_mv_blocks']),float(r['visible_mv_pct']),float(r['pov_visible_mv_pct']) if r['pov_visible_mv_pct'] else None,float(r['visible_skip_pct'])] for r in modes])
print('Block summary SHA-256',sha('../bench/mv/results/summary.csv'))""")
if Path('../bench/mv/results/lpddr/summary.csv').exists():
    md("""### Physical LPDDR4 streams against the on-chip controls

Each displacement and skip decision comes from decoding the measured packets. The last two columns count disagreements at the same visible inter block, as a percentage of these blocks. A dash marks an unpaired sample. In particular, the live recordings occurred at different times.""")
    run("""folder=Path('../bench/mv/results/lpddr')
proof=read(folder/'manifest.json')
assert proof['status']=='PASS' and sha(folder/'summary.csv')==proof['csv_sha256']['summary.csv']
with (folder/'summary.csv').open() as f:lp=[r for r in csv.DictReader(f) if r['subset']=='all']
assert sum(int(r['frames']) for r in lp)==proof['pictures']
table('Group|Source|Size|Pictures|Inter blocks|Motion %|Skip %|Motion differs %|Skip differs %',
    [[r['group'],r['source'],r['height'],int(r['frames']),int(r['visible_last']),
      *[float(r[k]) if r[k] else None for k in ('visible_mv_pct','visible_skip_pct','mv_disagreement_pct','skip_disagreement_pct')]] for r in lp])""")
run("""r=read('../skip/results.json')['all']
table('Replay pictures|Blocks|Skipped|Saved bytes|Savings',[[r['frames'],r['blocks'],r['skipped'],r['saved'],f"{100*r['saved']/r['bytes_original']:.3f}%"]])
with open('../global/boardC-full-summary.csv') as f:motion=list(csv.DictReader(f))
table('Translation test|Mean absolute error|Error reduction %|Clips improved|Clips worse',[[q['mode'],float(q['mae']),float(q['reduction_pct']),q['clips_improved'],q['clips_worse']] for q in motion])""")
chart('../global/boardC-full.png')
if any('-mv' in q['group'] for q in file('profiles.json')):
    md("""### Selector sweep
Every row covers the same sixteen one-second, 480p windows. The board prefix denotes physical hardware and the rtl prefix denotes cycle simulation. The mode byte controls the minimum luma gain required to pay for vector syntax. Code 255 disables displaced candidates. These settings are exploratory.""")
    run("""table('Mode|kb/s|VMAF 50|SSIM 50|POV 50|Tracking|Ready p95|Link p95|Late|Excess windows',
         [[q['group'],two(q['kbps']),two(q['d50_vmaf']),q['d50_ssim'],two(q['pov_d50']),q['d50_tracking'],two(q['p95_ms']),two(q['delay_p95']),q['d50_late'],q['window_fail']] for q in profiles if '-mv' in q['group']])""")
md("""## 6 Implementation and bench evidence

Resource counts come from mapped reports. The slice column comes from placement. Two MULT9 units correspond to one 18-bit multiplier equivalent. The LPDDR4 totals include controller and PHY integration. Clock targets are 250 MHz for DMA and 83⅓ MHz for the codec. Revised LPDDR4 builds use a separate 62.5 MHz clock for APB programming and training. LPDDR4 uses the shared 83⅓ MHz AXI interface and the vendor PHY. The controller license on this bench is for hardware evaluation.

Each timing row lists slack in nanoseconds. Negative slack fails the corresponding requirement. The error count sums endpoints across corners. Timing alone does not authorize a board load. IO, coverage, design-rule and image checks are independent. The initial G and H routes used superseded pad settings. The next pair confirmed the revised pin settings and was stopped when we identified the controller programming clock issue. Only the image digests backed by a successful load and a complete capture establish FPGA results. Vendor-calibrated DDR I/O is outside ordinary fabric setup and hold analysis. The vendor guide documents that coverage boundary in sections 2.4.1.2 and 7.2.2 of FPGA-IPUG-02127-2.2.""")
run("""unique={}
for v in impl:
    if unique.get(v['arch'],{}).get('stage')!='SRAM tested':unique[v['arch']]=v
table('Image|Memory|LUT4 / 79,872|FF|Slices / 39,936|EBR / 208|LRAM / 7|MULT9 / 312|ACC54 / 78',
      [[v['arch'],v['store'],v['LUT4'],v['FF'],v.get('slices'),v['EBR'],v['LRAM'],v['MULT9'],v['ACC54']] for v in unique.values()])
table('Route|Stage|Setup hot|Setup cold|Hold cold|Errors|MPW',
      [[v.get('directory',v['arch']+'/'+v.get('map','map')),v['stage'],v.get('setup_hot_ns'),v.get('setup_cold_ns'),v.get('hold_cold_ns'),v.get('violations'),v.get('mpw_errors')] for v in impl])
receipts=read('sessions.json')
for receipt in receipts:
    r=unique[receipt['arch']]
    assert r['sha256']==receipt['image'] and r['stage']=='SRAM tested'
    assert not (r['mpw_errors'] or r['violations'])
table('Motion build|Route|Setup hot|Setup cold|Hold cold|EBR|LRAM|LUT4|FF|Slices',
      [[v['arch'],v['directory'],v['setup_hot_ns'],v['setup_cold_ns'],v['hold_cold_ns'],v['EBR'],v['LRAM'],v['LUT4'],v['FF'],v['slices']] for v in unique.values() if v['arch'] in ('F','H')])
table('Session|SRAM verified|Flash programmed|Restored|Image SHA-256',
    [[v['folder'].split('/')[-1],v['load_verified'],v['flash_programmed'],v['restored'],v['image'][:18]+'…'] for v in receipts])
assert all(v['load_verified'] and v['restored'] and not v['flash_programmed'] for v in receipts)""")
md("""## 7 How to interpret the evidence

VMAF uses the v0.6.1 model with float SSIM. Decoder output is cropped to the active raster and resized bicubically to the 1080p reference for presentation scores. Feature tracking uses a central eleven-frame window. YOLOX and Tesseract compare the first picture of the window with the corresponding source outputs. These are preservation rates relative to detected source targets. They are sensitive to scene choice and do not establish obstacle avoidance performance. A dash means that no targets or measurements were available. Task sample counts stay visible even for complete playbacks.

[Scene data](scenes.csv) · [Profiles](profiles.csv) · [Deadline sensitivity](margin.csv) · [Keyframe positions](phase.csv) · [Matched changes](paired.csv) · [Live runs](camera-runs.csv) · [Memory traffic](memory.csv) · [Routes](implementation.csv) · [Session receipts](sessions.csv) · [Case manifest](input-manifest.csv) · [Image manifest](image-manifest.csv) · [Reproduction notes](../README.md)""")
run("""total_samples=total_pictures=0
for a in 'EFGHJK':
    checkpath=Path('../../'+a+'/results/last.json')
    if not checkpath.exists():continue
    proof=read(checkpath)
    assert proof['status']=='PASS' and not proof['issues']
    runs=list(proof['groups'].values())
    total_samples+=sum(g['scenes'] for g in runs)
    total_pictures+=sum(g['pictures'] for g in runs)
    assert all(g['passed']==g['scenes'] for g in runs)
    print(a,'verified reconstructed references for',sum(g['pictures'] for g in runs),'pictures in',sum(g['scenes'] for g in runs),'physical runs')
    more=checkpath.with_name('last-more.json')
    if more.exists():
        extra=read(more)
        assert extra['status']=='PASS' and not extra['issues']
        assert all(g['passed']==g['scenes'] for g in extra['groups'].values())
        total_samples+=sum(g['scenes'] for g in extra['groups'].values())
        total_pictures+=sum(g['pictures'] for g in extra['groups'].values())
        print(a,'additional cadence trials verified',sum(g['pictures'] for g in extra['groups'].values()),'pictures')
print('New physical trials',total_samples,'verified pictures',total_pictures)
protocol=read('protocol-lpddr.json')
assert not protocol['issues'] and all(v['encodes']==v['verified'] for v in protocol['groups'].values())
assert sum(v['pictures'] for v in protocol['groups'].values())==sum(v['pictures'] for v in commits)==119610
assert sum(v['encodes'] for v in protocol['groups'].values())==sum(v['captures'] for v in commits)==289
assert sum(v['verified_bytes'] for v in commits)==63794618880
print('LPDDR4 audits reconciled all frame counters across four physical sessions')
for m in read('image-manifest.json'):
    assert m['sha256']==sha(Path('../..')/m['path'])
verified=read('input-manifest.json')
physical_cases=[v for v in verified if v['image']]
assert len(physical_cases)==total_samples==820
assert sum(len(read(Path('../..')/v['path']/'encode.json')['source_frames']) for v in physical_cases)==total_pictures==283642
for v in verified:
    folder=Path('../..')/v['path']
    assert sha(folder/'stream.obu')==v['stream_sha256']
    assert sha(folder/'encode.json')==v['encoded_meta']
    assert sha(folder/'stream.csv')==v['trace_sha256']
    assert sha(folder/'score.json')==v['score'] and sha(folder/'scores.json')==v['trace']
print(len(verified),'complete camera, replay and simulated samples matched file manifests')
for name in ('input-manifest.csv','image-manifest.csv','profiles.csv','scenes.csv','phase.csv','camera-runs.csv','paired.csv','memory.csv','implementation.csv','sessions.csv','recovery.json','protocol-lpddr.json','regions.json','commits.csv','ten-window-totals.csv','flight-AV1.zip'):
    print(sha(name),name)""")
doc=nb.v4.new_notebook(cells=cells)
doc.metadata.kernelspec=dict(name='scu200-camera',display_name='Python (SCU200 Camera)',language='python')
NotebookClient(doc,kernel_name='scu200-camera',timeout=180).execute()
nb.validate(doc)
assert all(c.execution_count and not any(o.output_type=='error' for o in c.outputs) for c in doc.cells if c.cell_type=='code')
nb.write(doc,'FPV800-memory.executed.ipynb')
exporter=HTMLExporter(template_name='lab',exclude_input=True,exclude_input_prompt=True,exclude_output_prompt=True)
exporter.mathjax_url='';exporter.require_js_url='';exporter.jquery_url=''
body,_=exporter.from_notebook_node(doc)
body=re.sub(r'<script\b[^>]*>.*?</script\s*>','',body,flags=re.S|re.I)
body=body.replace('<title>Notebook</title>','<title>FPV at 800 kb/s · CertusPro-NX</title>')
body=body.replace('</head>','''<style>
body.jp-Notebook{max-width:1300px;margin:auto;padding:16px 18px 48px}
body .jp-RenderedHTMLCommon{line-height:1.62}body .jp-RenderedHTMLCommon p{max-width:100ch}
body .jp-RenderedHTMLCommon h2{border-top:1px solid #b2c7d5;padding-top:22px}
body img{border-radius:10px}body .jp-RenderedHTMLCommon th{color:#fff!important}
body .jp-RenderedHTMLCommon h1{font-size:2.5em;letter-spacing:-.035em;font-weight:650}
body .jp-RenderedHTMLCommon a{color:#007574}</style></head>''')
Path('report.html').write_text(body)
print('PASS',sum(c.cell_type=='code' for c in doc.cells),'executed cells')
