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
md("""# Flight video at 800 kb/s · Testing motion and filtering

**Native 854 × 480 at 30 Hz · 16 recordings · Two independent physical CertusPro-NX encoders**

A single LFCPNX-100 runs one SRAM image at a time. F stores one reconstructed LAST reference on chip. H uses FPGA-attached LPDDR4 with two alternating slots and readback. The host supplies native I420. The FPGA does no scaling. The board selects motion vectors, predicts pixels, transforms, quantizes, entropy-codes and reconstructs its reference. Host code conditions native luma, assembles the AV1 OBUs and enforces the packet budget.""")
md(Path('decision.md').read_text())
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
        d=evidence_dir(r)
        assert sha(d/'verified.json')==r['receipts']
        for f,h in json.loads((d/'verified.json').read_text()).items():assert sha(d/f)==h
        assert not (d/'stream.obu').exists() and not (d/'live.i420').exists()
        folder=(Path('../logs') if s=='final' else source/'again/logs')/r['session']
        for tag in ('trial','rollback'):
            evidence=json.loads((folder/(tag+'-receipt.json')).read_text())
            assert evidence['load_verified'] and evidence['exit']==0 and not evidence['flash_programmed']
    for a in 'FH':
        for focus in ('full','holdout'):
            cs=[r for r in clips[s] if r['scope']==focus and r['arch']==a]
            assert [r['scene'] for r in cs]==[f'{i:02}' for i in range(1,17)]
            for category,sample_clips in [('flight',cs[:2]),('suite',cs)]:
                z=choose(s,focus+'_'+category,a)
                for field in ('held_vmaf','held_neg','held_ssim','d50_vmaf','d50_neg','d50_ssim'):
                    assert math.isclose(z[field],st.mean(r[field] for r in sample_clips))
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
        meta=json.loads((evidence_dir(r)/'audit.json').read_text())
        stamp=(r['source_sha256'],r['input_sha256'],meta['keys'],meta['cuts'])
        assert signatures.setdefault(k,stamp)==stamp
        assert filtered.setdefault((s,k),r['filtered_sha256'])==r['filtered_sha256']
assert len(set(r['image'] for r in read('receipts') if r['experiment'].startswith('host')))==2
print('Verified 16 matched sources, native input hashes, playback counts, score tables and volatile programming receipts.')
''')
md("""## 1 · What changed in flight?

The primary score gives each flight equal weight. All 16 clips reserved frame 540 through the end for this comparison. The short tuning runs used the beginnings of the recordings. The later sections informed an earlier motion analysis, so they are familiar footage. These are two flights, so generalization to other locations, light levels and pilots remains uncertain.

All scores use the original unfiltered 1080p30 source on the presentation clock. Each native input is prepared on the host. At the receiver the 854 × 480 picture is cropped from its coded padding and scaled to 1080p for measurement. Every display tick selects the newest picture delivered by the deadline. Early blanks score zero. VMAF NEG suppresses enhancement gain, and SSIM measures structural similarity. Higher values are better.""")
run("""for scope in ('holdout_flight','holdout_suite','full_flight','full_suite'):
    print(scope.replace('_',' ').title())
    table('Hardware|Ticks|VMAF|VMAF 50 ms|NEG 50 ms|SSIM 50 ms|Late in sample',
        [[n,r['scored_frames'],r['held_vmaf'],r['d50_vmaf'],r['d50_neg'],r['d50_ssim'],r['late_scored']] for n,r in series(scope)])
picture('motion.png')
picture('changes.png')""")
md("""### Flight targets

The test plan set targets of 21 VMAF before filtering, 23 with the display filter, 0.690 SSIM before filtering and p95 below 39 ms. The quality thresholds here use only the two reserved flight segments. Timing and drops use both entire flight files, before receiver processing. The search is for a practical 800 kb/s tradeoff. A favorable average does not establish suitability for piloting.""")
run("""trials={r['experiment']:r for r in read('comparison') if r['scope']=='holdout_flight'}
def test(v,goal,upper=False):
    good=v<goal if upper else v>=goal
    return ('Pass ' if good else 'Miss ')+f'{v:.3f}'
table('Run|VMAF ≥ 21|Display ≥ 23|SSIM ≥ 0.690|p95 below 39 ms|Encode skips|Decode losses',
      [[name,test(r['d50_vmaf'],21),test(r['new_display'],23),test(r['d50_ssim'],.69),test(r['delay_p95'],39,True),
        r['encode_skips'],r['decoder_drops']] for name,r in trials.items()])""")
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

Ten windows of eleven pictures per recording test feature survival after ten frame intervals. YOLOX detections and OCR words use the first tick of each window. The reference is the same detector or OCR engine operating on the source. These counts estimate preservation of source results. The deadline sets which decoded picture is available as input. It excludes task execution time. A dash means there was no source target. The chroma column is mean absolute error against unfiltered native U and V samples in 8-bit values.""")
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
md("""## 5 · Separating receiver gains from encoder gains

Each new stream has an identity copy, the previous filter, a new display filter and a separate tracking filter. The first two allow a comparison on identical AV1 bytes with matching picture timestamps. The display treatment corrects block seams and boosts local contrast. The tracking treatment reduces high-frequency contrast, without seam correction. The settings were fixed using short training samples. Neither filter changes the LAST reference. Processing times are measured CPU call times on this AVX-512 host. Each path has its own serial queue. Running all downstream applications together on a flight computer has yet to be timed.

The tracking row measures feature survival. Its picture quality, detector and text columns are intentionally empty. The detector and OCR can instead use the display path. All receiver timing rows cover only the labeled sample.""")
run("""receivers=read('final_receiver')
for scope in ('holdout_flight','holdout_suite','full_flight','full_suite'):
    print(scope.replace('_',' ').title())
    group=[r for r in receivers if r['scope']==scope]
    names=dict(copy='Identity copy',current='Previous display',filter='New display',track='Tracking only')
    table('Store|Receiver|VMAF|NEG|SSIM|Receiver p95 ms|Total p95 ms|Late|Late at +5 ms|Tracks|Objects|Words',
          [[family(r['arch']),names[r['process']],r['d50_vmaf'],r['d50_neg'],r['d50_ssim'],r['receiver_p95'],r['delay_p95'],r['late'],r['after5'],
            pct(r['track_match'],r['track_ref']),pct(r['object_match'],r['object_ref']),pct(r['word_match'],r['word_ref'])] for r in group])
for s in ('base','final'):
    for r in read(s+'_receiver'):
        if r['process']=='filter' and r['scope']=='holdout_flight':
            print(s.title(),family(r['arch']),'display flight VMAF',round(r['d50_vmaf'],4))""")
md("""## 6 · Hardware and timing

Both physical paths have a 250 MHz DMA interface and an 83⅓ MHz codec. All programmed candidates passed routing, DRC, grade 9 hot and cold setup and fast hold checks. Some other placements failed timing. The previous LPDDR4 image used a separate output-ready register and a second routing pass at the same placement. Every candidate uses the original board timing targets. The two independent decoders, dav1d and libaom, must match the checks over the 896 × 512 padded hardware references.""")
run("""picture('architecture.png')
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
md("""### Matched inputs and volatile hardware sessions

The native and conditioned input hashes and the keyframe schedules are compared across designs. With a common sender setting the motion controls also match. Timing-sensitive rate decisions at a keyframe can change the reconstruction on two independent runs. Previous packet sizes may then select different AQ modes. An inter difference is counted as new only when the preceding 128-bit LAST checks agree. Compressed packets and raw test pictures were discarded after verification.

Programmed images may overlap with background implementation and scoring jobs on other cores. Small timing gaps between runs cannot isolate the effect of memory technology. Each new programming session verifies the idle JTAG chain, loads volatile SRAM, checks the readied device and restores the resident image and stock driver.""")
run("""matches=rows('final_matched')
def count(field):return sum(int(r[field]) for r in matches)
assert count('pictures')==14850 and count('keys')==184
table('Pictures|Keys|Keys differing|AQ modes differing|New inter differences|Different packet lengths|Identical files',
      [[count('pictures'),count('keys'),count('different_keys'),count('different_aq'),count('inter_mismatch_after_equal_last'),
        count('different_lengths'),sum(r['same_OBU']=='True' for r in matches)]])
loads=rows('receipts')
assert all(r['streams']==r['removed_streams'] for r in loads)
table('Experiment|Image|Streams|Pictures|Keys|AV1 bytes|Removed streams',
      [[r['experiment'],r['route'],int(r['streams']),int(r['frames']),int(r['keys']),int(r['av1_bytes']),int(r['removed_streams'])] for r in loads])
print('Bench total',sum(int(r['frames']) for r in loads),'pictures in',len(loads),'SRAM sessions')""")
md("""## 7 · Selection experiments

### Adaptive allocation and motion price

All three settings were tested on both previous signed images, with 270 frames per flight and 90 for each other clip. All receive the same edge-conditioned pictures. Price 4 gives greater weight to the match error when comparing motion vectors. The AQ alternative keeps price 5 and switches from AQ 15 to 9 when 16 packets average under 1,800 bytes. A keyframe or eight packets averaging over 2,450 bytes restore AQ 15. AQ 15 uses the central allocation and suppresses residuals in fully padded blocks. AQ 9 retains a milder central bias and allows residuals on padded blocks.""")
run("""settings={'g001c5q15e':'5 · fixed','g001c4q15e':'4 · fixed','g001c5q15a':'5 · adaptive'}
for scope in ('screen_flight','screen_suite'):
    print(scope.replace('_',' ').title())
    table('Store|Price and AQ|kb/s|VMAF|NEG|SSIM|p95 ms|Late',
          [[family(r['arch']),settings[r['entry']],r['kbps'],r['d50_vmaf'],r['d50_neg'],r['d50_ssim'],r['delay_p95'],r['late']] for r in read('tune_summary') if r['scope']==scope])
table('Run|Source|Frames|Frames using AQ 9|Percent',
      [[r['experiment'],r['name'],r['pictures'],r['fallback'],100*r['fallback']/r['pictures']] for r in read('adaptive') if r['fallback']])""")
md("""### Full recording comparisons

The first test uses the 9-position images with the revised control software. Each further physical result uses the same host controls and displays. The 11-position motion search retains all nine 16-pixel offsets including zero, and adds horizontal ±32-pixel vectors. The 15-position option adds ±4 and ±8 and stores chroma in four 2 × 8 strips per plane. Candidate comparisons use price 5. The following rows include only full physical replays. The label identifies the actual routed image. Receiver scores include the measured processing time.""")
run("""for scope in ('holdout_flight','holdout_suite','full_suite'):
    print(scope.replace('_',' ').title())
    table('Run|Image|Full file kb/s|VMAF|NEG|SSIM|Old display|New display|Display NEG|Tracks on branch|Display p95 ms|Display late|Display late at +5 ms',
        [[r[k] for k in ('experiment','route','kbps','d50_vmaf','d50_neg','d50_ssim','old_display','new_display','display_neg','tracking_branch','display_p95','display_late','display_late_plus5')]
         for r in read('comparison') if r['scope']==scope])
print('Full suite at a 50 ms deadline. A late picture can still appear on a later tick. An unused picture never appears.')
table('Run|Skipped|Decoder drops|Late|Repeats|Unused|Display late|Display repeats|Display unused|Display blank',
    [[r[k] for k in ('experiment','encode_skips','decoder_drops','late','repeats','unused','display_late','display_repeats','display_unused','display_blank')]
        for r in read('comparison') if r['scope']=='full_suite'])""")
md("""### Did the sender stall recur?

The 11-position on-chip run on Mountain Drive began one picture 18 ms late. To check repeatability, we replayed the entire clip under the same configuration in a separate SRAM session. The original run remains in every comparison. One repeat can identify a transient delay but cannot establish its cause or recurrence rate.""")
run("""replay=read('repeat')
assert len(replay)==2
table('Run|Longest wakeup lag ms|Frame|DMA at that frame ms|p95 ms|Max ms|Late|Repeats|Unused|VMAF 50 ms',
      [[r[k] for k in ('experiment','max_start_lag_ms','max_start_frame','dma_here_ms','delay_p95','delay_max','late','repeats','unused','d50_vmaf')] for r in replay])
print('Byte-identical AV1 on both attempts',replay[0]['bits']==replay[1]['bits'])""")
md("""### Display and tracking settings

The filter screen compared native alternatives on 88 sampled on-chip flight ticks. The shortlist prioritized VMAF with SSIM and NEG checks. A separate 540-tick LPDDR4 confirmation covered the same two source prefixes. The tracking screen used 48 nonoverlapping eleven-picture windows. The short receiver checks and full playback tables have different sampling and denominators.""")
run("""options=rows('../terra/screen')
print(len(options),'sampled display configurations')
table('Variant|VMAF|NEG|SSIM|Δ VMAF|Δ NEG|Δ SSIM|Eligible',
      [[r['name'],*[float(r[k])for k in ('vmaf','neg','float_ssim','delta_vmaf','delta_neg','delta_float_ssim')],r['eligible']]for r in options[:10]])
table('Trial|Filter|VMAF|NEG|SSIM|Y PSNR|Filter p95 ms|Late',
      [[r['trial'],r['process'],*[float(r[k])for k in ('d50_vmaf','d50_neg','d50_ssim','psnr_y','receiver_p95_ms')],r['late']]for r in rows('../terra/confirmation') if r['process']!='track'])
table('Memory|Tracking input|Matched|Source|Percent',
      [[family(r['arch']),r['method'],int(r['track_match']),int(r['track_ref']),float(r['pct'])] for r in rows('../terra/tracking')])""")
md("""### Simulation and implementation tradeoffs

The direct on-chip simulation counts codec clocks. The LPDDR4 simulation includes ingress and a stalled AXI responder. Neither establishes end-to-end delivery. The results below average the two flight prefixes with equal weights. Compare alternatives on matching lengths within each harness. The DMA test compares the same edge-conditioned key and inter pair and keeps the checked output envelope unchanged. Reducing input padding saves time on a key, while encoder backpressure absorbs most of that saving on the inter picture. The physical entries retain 64 padding words per 16 × 16 block and the trailing 4,096-byte guard.

CDEF denotes the constrained directional enhancement filter. The LPDDR4 timing experiment assumes the filter cost is either charged before delivery or overlapped with transmission. Background scheduling needs an independent hardware implementation and verification of the filtered LAST reference. The signed images exclude in-loop CDEF.""")
run("""table('RTL trial|Ticks|VMAF|NEG|SSIM|kb/s|Mean ms|Peak picture B|Peak 30 B',
    [[r['variant'],int(r['pictures']),*[float(r[k]) for k in ('vmaf','neg','float_ssim','kbps','mean_ms_at_83_333MHz')],int(r['peak_bytes']),int(r['peak_rolling_30'])] for r in rows('../sol/results/paired') if int(r['pictures'])>=60])
dma=read('../astra/verified')
table('Simulation|Input bytes|Requests|Key ms|Inter ms|Negative checks',
      [[key,r['h2c'],r['requests'],*r['edge']['dma_ms'],r['negative']]for key,r in dma.items()])
table('CDEF model|Schedule|Frames|Filter ms|p95 ms|Late|Late +5 ms',
      [[r['scene'],r['position'],int(r['frames']),float(r['filter_ms']),float(r['d95_ms']),int(r['late']),int(r['late_plus5'])] for r in rows('../terra/budget') if r['extra_ms'] in ('0','0.0') and r['stall_scale'] in ('0','1')])""")
md("""## 8 · Why 480p30?

The earlier physical size screen covered the first 30 source ticks of all 16 files at each resolution. This table gives historical context only. The all-key path has no reference. The LPDDR4 K path uses a same-position predictor. F and H in that earlier screen used nine positions with older motion and allocation settings. The on-chip J build tested same-position prediction at 540p. The new motion and allocation policy was tested at 480p30 only. The earlier [size study](../../E/results/decision.md) and [cadence study](../../reports/profiles.csv) include different sampling and pacing.

The short tests gave little reason to prefer 720p or 1080p for flight. Dropping to 15 fps doubles the time between fresh pictures to 66.7 ms. The full-file study here keeps 30 fps to preserve piloting response.""")
run("""earlier=rows(str(source/'E/results/profiles'))
types={'A':'All-key','K':'LPDDR4 • center','J':'Internal • center','H':'LPDDR4 • motion','F':'Internal • motion'}
past=[r for r in earlier if r['group'] in ('board','boardK','boardJ','boardF','boardH') and r['arch'] in types and int(r['fps'])==30]
assert all(int(r['frames'])==480 for r in past)
table('Historical encoder|Height|kb/s|VMAF 50 ms|Flight VMAF 50 ms|Late out of 480',
    [[types[r['arch']],int(r['height']),float(r['kbps']),float(r['d50_vmaf']),float(r['pov_d50']),int(r['d50_late'])] for r in sorted(past,key=lambda r:(int(r['height']),r['arch']))])
cadence=[r for r in rows(str(source/'reports/profiles')) if r['group']=='board' and r['arch']=='A' and r['height']=='480']
table('Historical all-key 480p|Picture interval ms|kb/s|VMAF 50 ms|SSIM 50 ms',
    [[r['fps']+' fps',1000/int(r['fps']),float(r['kbps']),float(r['d50_vmaf']),float(r['d50_ssim'])] for r in cadence])""")
md("""## 9 · Camera coverage

The CrossLinkU camera was absent during this round. The two live captures used F/mix9 and H/mix3, which predate both this round and its comparison baseline. Each had a different capture. A 1920 × 1080 YUYV source was converted to the encoder input size on the host. Gaps count missing camera sequence numbers. These tests cannot establish camera latency for the new bitstreams.""")
run("""table('Previous camera run|Frames|Camera gaps|Skips|Drops|FPS|kb/s|VMAF 50 ms|SSIM 50 ms|Delivery p95 ms',
      [[{'F':'On-chip mix9','H':'LPDDR4 mix3'}[r['arch']],r['packets'],r['camera_gaps'],r['encode_skips'],r['decoder_drops'],r['receipt_fps'],r['kbps'],r['d50_vmaf'],r['d50_ssim'],r['delay_p95']] for r in read('previous_camera')])""")
md("""## Evidence

[Interactive comparison](radar.html) · [Complete results](final_summary.csv) · [All clips](final_scenes.csv) · [Previous hardware](base_summary.csv) · [Receiver](final_receiver.csv) · [Hardware](final_hardware.csv) · [Route attempts](routes.csv) · [Sessions](final_sessions.csv) · [Programming receipts](receipts.csv) · [Previous live captures](previous_camera.csv) · [Motion and AQ](tune_summary.csv) · [Physical comparisons](comparison.csv) · [Matched clips](final_matched.csv) · [Latency sensitivity](delay.csv)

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
