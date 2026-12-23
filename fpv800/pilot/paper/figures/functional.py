"""Print figures for the two 11-position pilots. No pixel or hardware access.

Run /usr/bin/python3 -B pilot/paper/figures/functional.py from fpv800.
The fpga-diagrams vector library provides measured type widths, symbols and
the common PDF, SVG and PNG export chain. Receipts are checked before drawing.
"""
from pathlib import Path
from hashlib import sha256
from tempfile import TemporaryDirectory
import json
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SK = Path.home()/'.codex/skills/fpga-diagrams'
sys.path.insert(0, str(SK/'scripts'))
from art import Art, render, width, SANS, MONO

W, H = 1000, 1310
INK = '#102b40'
TEXT = '#18394f'
MUTED = '#385365'
WHITE = '#ffffff'
PAPER = '#f3f6f9'
LINE = '#c4d1da'
TEAL = '#006957'
BLUE = '#175a96'
GOLD = '#8e4102'
VIOLET = '#5e4392'
TINT = {INK:'#edf2f6', TEAL:'#e4f5ef', BLUE:'#e8f1fb', GOLD:'#fff0dc', VIOLET:'#f0ecfa'}
ROUTES = {'F':'radio7','H':'radio3'}
ICONS = (SK/'assets/icons.svg').read_text()


def require(value, label):
    if not value:
        raise ValueError(label)


def evidence():
    """Verify the input sources, selected bitstream IDs and STA summaries."""
    source = {}
    def grab(name):
        raw = (ROOT/name).read_bytes()
        source[str(name)] = sha256(raw).hexdigest()
        return raw.decode()
    def load(name):
        return json.loads(grab(name))
    routes = load('pilot/results/routes.json')
    facts = {}
    common = ('strip_store.sv','last_stream.sv','last_worker.sv','motion_cache.sv',
              'fpv_mv_syntax.sv','aligned_sad.sv','av1_fixed_tile.sv','av1_tile_coeff_queue.sv')
    for a, run in ROUTES.items():
        config = load(f'pilot/bench/radio{a}.json')
        row, = [r for r in routes if r['arch']==a and r['run']==run]
        require(row['status']=='Signed off' and config['route']==f'{a}/build/{run}', 'route')
        audit = load(config['route']+'/audit.json')
        require(not audit['issues'], 'physical audit')
        require(config['image']==row['bitstream']==audit['route']['hashes']['routed.bit'], 'image')
        require(row['sta']==audit['route']['hashes']['routed.twr'], 'timing')
        require(config['modes']==['g001c5q15k45j'] and config['input_bytes']==1150976, 'sender')
        path = Path(config['mapping'])
        manifest = dict((k,h) for h,k in (s.split() for s in grab(path/'inputs.sha256').splitlines()))
        require(source[str(path/'inputs.sha256')]==audit['again']['map'], 'map manifest')
        rtl = {}
        special = ('motion_last.sv','last_ram.sv') if a=='F' else ('motion_axi.sv',)
        for name in common + ('ingress_pair.sv','board_top.sv') + special:
            p = path/'inputs'/name
            rtl[name] = grab(p)
            require(source[str(p)]==manifest['inputs/'+name], str(p))
        require("budget<=16'd3186; step_q12<=16'd7163;" in rtl['ingress_pair.sv'], 'profile')
        require('candidate < 11' in rtl['motion_cache.sv'], 'search width')
        require("aq_center ? 16'd12288 : 16'd4547" in rtl['last_stream.sv'], 'allocation')
        for corner in ('setup_hot','setup_cold','hold_cold'):
            require(row[corner+'_failures']==0 and row[corner+'_ns']>=0, corner)
        facts[a] = dict(route=config['route'], image=config['image'], entry=config['modes'][0],
                        use=audit['map']['resources'], timing={k:row[k] for k in
                        ('setup_hot_ns','setup_cold_ns','hold_cold_ns')})
    for name in common:
        require(source['F/build/map_radio/inputs/'+name]==source['H/build/map_radio/inputs/'+name], name)
    for name in ('F/bench/key_policy.py','H/bench/key_policy.py','pilot/terra/filter.cpp',
                 'pilot/bench/pacedF.py','pilot/bench/pacedH.py','pilot/bench/policy.py',
                 'pilot/bench/limit.py','pilot/bench/measure.py','pilot/astra/score.py',
                 'pilot/astra/settings.py','pilot/astra/track_branch.py',
                 'pilot/astra/adaptive.cpp','F/verify/check_last.py','H/verify/check_last.py'):
        grab(name)
    return dict(designs=facts, sha256=source)


def init(title, sub, number):
    b = Art()
    b.rect(0,0,W,H,WHITE)
    # The skill icons were drawn for a dark poster. Re-ink them for paper.
    defs = ICONS[ICONS.index('<defs>'):ICONS.index('</defs>')+7]
    b.add(re.sub(r'rgb\([^)]+\)',INK,defs))
    b.rect(8,3,7,22,TEAL,1)
    b.mono(28,21,'TRANSCODIUM   /   CERTUSPRO-NX LFCPNX-100',17,TEAL)
    b.mono(991,21,'F · radio7   |   H · radio3   /   '+number,17,MUTED,'end')
    b.txt(7,65,title,35,INK,fit=985)
    b.txt(9,96,sub,18,MUTED,bold=False,fit=982)
    return b


def label(b,x,y,s,size=18,color=TEXT,where='start',bold=False,limit=980,mono=False):
    face = MONO if mono else SANS
    actual = min(size,limit*size/width(s,size,face,bold))
    require(actual>=15.65, f'Label too long ({actual:.2f}) {s}')
    b.txt(x,y,s,actual,color,where,bold,font=face)


def line(b, points, c, thickness=2.6, dotted=False, arrow=True, halo=None):
    """Orthogonal lines with a white gap at any unconnected crossing."""
    d = 'M'+' L'.join(f'{x} {y}' for x,y in points)
    if halo:
        b.path(d,stroke=halo,w=thickness+7)
    dash = ' stroke-dasharray="7 5"' if dotted else ''
    b.add(f'<path d="{d}" fill="none" stroke="{c}" stroke-width="{thickness}" stroke-linejoin="round"{dash}/>')
    if arrow:
        (x0,y0),(x,y) = points[-2:]
        angle = 90 if y>y0 else -90 if y<y0 else 180 if x<x0 else 0
        b.add(f'<path transform="translate({x} {y}) rotate({angle})" d="M-10 -6 L0 0 L-10 6" stroke="{c}" stroke-width="{thickness}" stroke-linejoin="round" fill="none"/>')


def icon(b,x,y,kind):
    scale = {'pcie':.56,'source':2.15,'forward':2.15,'quant':2.15,'memory':.71,
             'host':1.72,'inverse':2.15,'chip':1.55,'state':1.7,'tile':1.8}.get(kind,1.6)
    b.add(f'<use xlink:href="#icon-{kind}" transform="translate({x} {y}) scale({scale})"/>')


def panel(b,y,h,num,name,extra='',color=INK):
    b.rect(3,y,994,h,PAPER,11)
    b.rect(21,y+12,39,29,color,5)
    b.mono(40.5,y+33,num,17,WHITE,'middle')
    label(b,73,y+34,name,21,color,bold=True,limit=540)
    if extra:
        label(b,973,y+33,extra,17,MUTED,'end',True,limit=455)


def block(b,x,y,title,rows,c=BLUE,kind=None,w=284,h=110):
    b.rect(x,y,w,h,TINT[c],7)
    b.rect(x,y,4,h,c,2)
    edge = 46 if kind else 13
    if kind:
        icon(b,x+25,y+23,kind)
    label(b,x+edge,y+30,title,19.6,c,bold=True,limit=w-edge-10)
    for n,t in enumerate(rows):
        label(b,x+14,y+59+n*24,t,17.8,TEXT,limit=w-24)


def basic(b,x,y,title,sub,c,wide=284):
    b.rect(x,y,wide,68,TINT[c],7)
    b.rect(x,y,4,68,c,2)
    label(b,x+14,y+26,title,18.6,c,bold=True,limit=wide-26)
    label(b,x+14,y+51,sub,17.3,TEXT,limit=wide-24)


def shared():
    b=init('AV1 data path and latency model',
           'One AV1 stream at 854 × 480 and 30 fps. F and H differ in how they preserve the previous picture.', '01')
    x1,x2,x3 = 28,358,688
    # Sender runs in host software. The frame identifier carries key and AQ controls.
    panel(b,115,169,'01','Sender host',color=TEAL)
    label(b,973,148,'One LPC7 request per picture   ·   Recent packet sizes select AQ15 or AQ9',17,TEAL,'end',True,limit=717)
    block(b,x1,169,'Native I420',('854 × 480 at 30 Hz','No scaling on the FPGA'),TEAL,'source',h=101)
    block(b,x2,169,'Choose picture type',('Key at start, cut or 45 frames','Otherwise predict from LAST'),TEAL,h=101)
    block(b,x3,169,'Condition and tile',('Motion-aware luma filter','Morton order per 64 × 64'),TEAL,h=101)
    for x in (x1,x2):
        line(b,[(x+284,219),(x+326,219)],TEAL)
    panel(b,301,542,'02','FPGA   /   AV1 encoder',color=BLUE)
    label(b,350,334,'PCIe DMA 250 MHz   ·   Codec 83.33 MHz',17,BLUE,bold=True,limit=420)
    line(b,[(830,270),(830,353)],BLUE)
    label(b,812,298,'1,150,976 B in',16.6,BLUE,'end',True)
    # Current pixels flow right-to-left in the first device row.
    block(b,x3,357,'Input ring',('16 slots for input blocks','Strip DMA padding'),BLUE,'pcie')
    block(b,x2,357,'Prediction',('Key → DC from top / left','Inter → 11 positions'),GOLD,'forward')
    block(b,x1,357,'Form residual',('16 × 16 luma residual','8 × 8 U/V, DC only'),GOLD)
    line(b,[(688,412),(646,412)],BLUE)
    line(b,[(358,412),(316,412)],GOLD)
    line(b,[(170,467),(170,520)],GOLD)
    block(b,x1,524,'DCT and quantization',('AV1 base Q index 160','Retain selected levels'),GOLD,'quant')
    block(b,x2,524,'Two-slot queue',('Levels and vector tag','Skip empty inter residuals'),GOLD,'tile')
    block(b,x3,524,'Entropy coder',('Syntax and CDF updates','Range coder emits a tile'),GOLD,'state')
    for x in (x1,x2):
        line(b,[(x+284,579),(x+326,579)],GOLD)
    block(b,x1,706,'Reconstruct',('Dequantize, inverse DCT','Add predictor and clip'),VIOLET,'inverse')
    block(b,x2,706,'Store LAST',('F · On-chip RAM','H · Two LPDDR4 slots'),VIOLET,'memory')
    block(b,x3,706,'Rate feedback',('Compare bytes with target','3,186 B tile threshold'),BLUE)
    # The chosen reconstruction goes through the local inverse path.
    line(b,[(85,634),(85,702)],VIOLET)
    line(b,[(312,761),(354,761)],VIOLET)
    # A separate tap observes actual coded tile bytes.
    line(b,[(735,634),(735,702)],BLUE,2.4,True)
    line(b,[(688,754),(663,754),(663,663),(230,663),(230,638)],BLUE,2.4,True)
    # The controller also feeds the vector price logic.
    line(b,[(336,663),(336,493),(413,493),(413,471)],BLUE,2.4,True,halo=PAPER)
    b.rect(332.5,659.5,7,7,BLUE,3)
    label(b,350,687,'Byte pressure',16.3,BLUE,bold=True)
    # Keep the readback wire separate from the output and pressure tap.
    line(b,[(498,706),(498,694),(653,694),(653,493),(574,493),(574,471)],VIOLET,2.8,halo=PAPER)
    # Key prediction uses current-picture reconstructed border sums.
    line(b,[(28,761),(15,761),(15,482),(373,482),(373,471)],VIOLET,2.2,halo=PAPER)
    label(b,30,506,'Edges',16.4,VIOLET,bold=True)
    label(b,594,517,'Prior block',16.4,VIOLET,'end',True)
    panel(b,859,165,'03','Host return and link model',color=TEAL)
    label(b,427,892,'800 kb/s gross assumed   ·   2% reserve',17,TEAL,bold=True,limit=405)
    line(b,[(911,634),(911,682),(984,682),(984,875),(910,875),(910,909)],BLUE)
    label(b,965,671,'Tile',16.5,BLUE,'end',True)
    label(b,964,853,'524,288 B out',16.5,BLUE,'end',True)
    block(b,x3,913,'Assemble AV1 OBUs',('Validate ID and tile','3,250 B goal with headers'),TEAL,'host',h=98)
    block(b,x2,913,'Payload gate',('98,000 B per rolling second','Charge split packets in full'),TEAL,h=98)
    block(b,x1,913,'Modeled FIFO',('784 kb/s net AV1 payload','Serialize at 98 B/ms'),BLUE,h=98)
    for x in (x3,x2):
        line(b,[(x,962),(x-42,962)],TEAL)
    # Each receiver branch has a separate clocked service queue.
    panel(b,1040,223,'04','Receiver replay','Latest eligible frame at tick + 50 ms',INK)
    line(b,[(170,1011),(170,1032),(15,1032),(15,1167),(25,1167)],BLUE)
    block(b,x1,1113,'Decode and crop',('896 × 512 coded pixels','854 × 480 visible pixels'),BLUE,h=110)
    basic(b,x2,1096,'Display filters','Copy, fixed or regional',TEAL)
    basic(b,x2,1180,'Tracking filter','Separate denoising pass',VIOLET)
    basic(b,x3,1096,'Display and tasks','VMAF, SSIM, YOLOX, OCR',TEAL)
    basic(b,x3,1180,'Lucas–Kanade','Plain or motion-seeded',VIOLET)
    line(b,[(312,1167),(335,1167),(335,1130),(354,1130)],TEAL)
    line(b,[(335,1167),(335,1214),(354,1214)],VIOLET)
    b.rect(331.5,1163.5,7,7,INK,3)
    line(b,[(642,1130),(684,1130)],TEAL)
    line(b,[(642,1214),(684,1214)],VIOLET)
    label(b,9,1293,'Delay includes sender time, modeled serialization and filter queues. Capture, decode, inference and scanout are excluded.',
          16.3,MUTED,limit=981)
    return b


def motion(b):
    panel(b,115,392,'01','Motion search and AV1 syntax','16 × 16 blocks   /   Whole-pixel offsets',GOLD)
    # Numbers are the candidate IDs in motion_cache and fpv_mv_syntax.
    offsets = [(-2,0,9),(-1,-1,5),(-1,0,1),(-1,1,7),(0,-1,3),(0,0,0),
               (0,1,4),(1,-1,6),(1,0,2),(1,1,8),(2,0,10)]
    b.rect(25,168,417,216,WHITE,8)
    label(b,43,194,'Candidate ID',17.5,INK,bold=True)
    label(b,421,194,'Offsets in pixels',16.6,MUTED,'end')
    for k in range(-2,3):
        x = 256+k*72
        label(b,x,222,f'{k*16:+d}' if k else '0',16,MUTED,'middle',True,mono=True)
        b.line(x,236,x,359,LINE,1.4)
    for k in range(-1,2):
        y = 298+k*50
        label(b,56,y+6,f'{k*16:+d}' if k else '0',16,MUTED,'middle',True,mono=True)
        b.line(87,y,425,y,LINE,1.4)
    for dx,dy,num in offsets:
        x,y = 256+dx*72,298+dy*50
        c = GOLD if abs(dx)==2 else INK if num==0 else BLUE
        b.rect(x-22,y-18,44,36,c,7)
        label(b,x,y+7,str(num),19,WHITE,'middle',True,mono=True)
    label(b,465,192,'Score all eleven positions',21,INK,bold=True)
    label(b,465,228,'J = SAD + 5 × (16 + 2p) × b',22,GOLD,bold=True)
    for i,t in enumerate(('SAD sums absolute luma errors on visible pixels.',
                          'p is byte pressure. b estimates vector signaling bits.',
                          'Six spatial neighbors supply the predictor context.',
                          'Reject out-of-bounds motion. Prefer zero on ties.',
                          'Replay the winner from the six-row cache.')):
        label(b,465,260+i*27,t,17.8,TEXT,limit=506)
    # These three modes are mutually exclusive, and NEWMV carries a
    # difference from the spatial predictor even when the residual is skipped.
    for x,w,mode,note in [(26,279,'GLOBALMV','Zero displacement'),
                          (319,305,'NEARESTMV','Reuse the nonzero predictor'),
                          (638,335,'NEWMV','Signal a delta up to ±64 px in x')]:
        basic(b,x,409,mode,note,GOLD,wide=w)
    label(b,28,497,'These are bitstream modes. Candidate IDs are internal. The encoder signals motion even when it skips residuals.',
          16.4,MUTED,limit=943)


def organization(b):
    panel(b,521,222,'02','One reconstructed picture','896 × 512 coded  /  854 × 480 visible',VIOLET)
    label(b,28,604,'1,792 blocks',23,INK,bold=True)
    label(b,28,633,'56 columns × 32 rows',16.6,MUTED)
    for k in range(17):
        x = 247+k*40
        c = VIOLET if k==16 else BLUE
        b.rect(x,578,38,36,c,3)
        label(b,x+19,602,'UV' if k==16 else str(k),16.2,WHITE,'middle',True,mono=True)
    label(b,247,640,'16 luma columns × 16 B',17,BLUE,bold=True)
    label(b,924,640,'One U/V pair + 14 zero bytes',17,VIOLET,'end',True)
    b.line(26,659,973,659,LINE)
    label(b,28,694,'17 × 128 bits = 272 B per block',20,INK,bold=True)
    label(b,972,694,'1,792 × 272 B = 487,424 B per picture',20,INK,'end',True)
    label(b,28,724,'A six-row cache surrounds a four-row stripe with its neighbors. Two rows survive each stripe advance.',
          17.2,MUTED,limit=944)


def resources(b, y, a, facts):
    item = facts['designs'][a]
    c = TEAL if a=='F' else BLUE
    for j,(title,key) in enumerate([('LUT4','LUT4s'),('FF','SLICE registers'),
                                   ('EBR','Block RAMs'),('LRAM','Large RAMs')]):
        x = 27+j*237
        n,cap = [item['use'][key][f] for f in ('used','capacity')]
        label(b,x,y,title,17,INK,bold=True)
        label(b,x+217,y,f'{n:,} / {cap:,}',16.6,c,'end',True,limit=160,mono=True)
        b.rect(x,y+12,217,7,LINE,2)
        b.rect(x,y+12,217*n/cap,7,c,2)


def stores(b, facts):
    for a, y, num in [('F',757,'03'), ('H',1008,'04')]:
        on = a=='F'
        col = TEAL if on else BLUE
        title = 'F  /  One on-chip picture' if on else 'H  /  Two LPDDR4 picture slots'
        slack = facts['designs'][a]['timing']
        panel(b,y,237,num,title,f'Hot setup {slack["setup_hot_ns"]:+.3f} ns   /   Cold hold {slack["hold_cold_ns"]:+.3f} ns',col)
        if on:
            basic(b,26,y+57,'Even blocks','4 × SP512K large RAMs',col,wide=275)
            basic(b,319,y+57,'Odd blocks','30 banks × 4 EBRs',col,wide=272)
            basic(b,646,y+57,'In-place update','Write after predictor delivery',col,wide=327)
            # Even and odd records form an adjacent pair. They are parallel
            # banks, not two stages in a cascade.
            line(b,[(301,y+89),(310,y+89),(310,y+46),(618,y+46),(618,y+89)],col,2.3,arrow=False)
            line(b,[(591,y+89),(643,y+89)],col,2.3)
            b.rect(614.5,y+85.5,7,7,col,3)
            text = 'Read pairs of 34 × 128-bit words. Replace only released blocks. Logical traffic is 974,848 B per inter picture.'
        else:
            basic(b,26,y+57,'Prior slot','Read 896 horizontal pairs',col,wide=275)
            basic(b,347,y+57,'Next slot','Write all 15,232 AXI beats',col,wide=277)
            basic(b,670,y+57,'Readback and commit','Verify before swapping slots',col,wide=303)
            label(b,324,y+98,'+',22,col,'middle',True)
            line(b,[(624,y+91),(667,y+91)],col,2.3)
            text = 'Each pair occupies 17 × 256-bit AXI beats. Prior read, write and readback move 1,462,272 B per inter picture.'
        label(b,28,y+157,text,17.2,TEXT,limit=945)
        resources(b,y+199,a,facts)
    label(b,8,1275,'Bars show whole-device mapped use. Slack comes from routed timing. Byte counts exclude bus overhead.',
          16.6,MUTED,limit=984)
    label(b,8,1301,'Keys omit the prior read. No reference crosses PCIe. Two decoders verify the 128-bit LAST check offline.',
          16.6,MUTED,limit=984)


def memory(facts):
    b=init('Motion vectors and reference storage',
           'LAST is the previous reconstructed picture. Both encoders search it on the FPGA and use the same AV1 syntax.', '02')
    motion(b)
    organization(b)
    stores(b,facts)
    return b


def main():
    facts = evidence()
    drawings = [
        ('functional',shared(),'AV1 data path and latency model',
         'Native host input, FPGA coding, prediction and rate loops, AV1 framing and separate receiver branches.'),
        ('functional-memory',memory(facts),'Motion vectors and reference storage',
         'Eleven candidates, AV1 mode signaling and the on-chip and LPDDR4 implementations of LAST.')]
    with TemporaryDirectory(dir=HERE,prefix='functional-') as tmp:
        d=Path(tmp)
        for name,b,title,desc in drawings:
            render(b,d/name,W,H,title,desc,scale=2)
        facts['generator_sha256']=sha256(Path(__file__).read_bytes()).hexdigest()
        facts['figures']={f.name:sha256(f.read_bytes()).hexdigest() for f in sorted(d.iterdir())}
        (d/'functional-sources.json').write_text(json.dumps(facts,indent=2)+'\n')
        for f in d.iterdir():
            f.replace(HERE/f.name)


if __name__=='__main__':
    main()
