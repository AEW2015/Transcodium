"""Functional E/F and K/H reference diagrams. Boxes carry no LUT scale."""
from pathlib import Path
from hashlib import sha256
import csv
import json
import sys
import tempfile
import math

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
SK=Path.home()/'.codex/skills/fpga-diagrams'
sys.path.insert(0,str(SK/'scripts'))
from compare import Drawing, ASSETS
from art import render, width
BG='#091523'; OUTER='#0e2032'; FG='#f1f6fa'; GRID='#37536a'; NOTE='#b0c6d9'
TEAL='#60ebc7'; GOLD='#ffca76'; BLUE='#a6d6ff'; VIOLET='#d1bbff'
PORT='#1c3852'; INPUT='#133b40'; CORE='#453325'; MEM='#30294d'; DEEP='#172e42'
W,H=1920,1170
def digest(path): return sha256(path.read_bytes()).hexdigest()
def check():
    """Reject silent changes to the geometry or staged RTL paths used here."""
    sources={}
    def read(tag,name,*needles):
        file=ROOT/tag/('build/map/inputs' if tag in 'EF' else 'build/map6/inputs')/name
        s=file.read_text()
        for term in needles:
            if term not in s: raise ValueError(f'{file} missing {term!r}')
        sources[str(file.relative_to(ROOT))]=digest(file)
        return s
    for tag in 'EFKH':
        read(tag,'last_stream.sv','allow_skip(!byte_key)')
        read(tag,'strip_store.sv','genvar i=0;i<4','[31:0] ram [0:255]')
        read(tag,'ingress_pair.sv','783360','CHECK_LO','CHECK_HI')
        if tag in 'EF':
            read(tag,'last_ram.sv','SP512K','k<30','part<4','mem [0:511]','lram_group')
        else:
            read(tag,'board_top.sv','.aclk_i(axi_clk)','.pclk_i(apb_clk)','ddr_trained')
            proof=ROOT/tag/'build/route63/audit.json'
            record=json.loads(proof.read_text())
            assert record['status']=='PASS_IN_SCOPE' and not record['issues']
            for corner in ['setup_hot','setup_cold']:
                assert record['route']['timing']['corners'][corner]['clocks']['apb_clk']['target']['period_ns']==16
            sources[str(proof.relative_to(ROOT))]=digest(proof)
            read(tag,'last_axi.sv' if tag=='K' else 'motion_axi.sv',
                 "30'h00400000","17'd15232","7'd64","axi_rdata!=wq")
        if tag in 'FH':
            read(tag,'motion_cache.sv','k<12','lane<4','fill_slot','aligned_sad','candidate < 9')
            read(tag,'aligned_sad.sv','baseline_sad','visible_rows')
        file=ROOT/tag/f'lpc7{tag.lower()}.py'
        s=file.read_text()
        for term in ('3133440','524288'):
            if term not in s: raise ValueError(file)
        sources[str(file.relative_to(ROOT))]=digest(file)
    for n in ['E/physical/README.md','E/ddr/standalone/bandwidth.csv','E/ddr/matched/shared/frames.csv']:
        sources[n]=digest(ROOT/n)
    with (ROOT/'E/ddr/standalone/bandwidth.csv').open() as inp:
        data=next(r for r in csv.DictReader(inp) if r['height']=='480')
    assert int(data['bytes_per_picture'])==56*32*272==487424
    assert int(data['logical_bytes_per_sec'])==487424*59
    assert int(data['verified_bytes_per_sec'])==487424*89
    assert int(data['write_bursts'])==int(data['prior_bursts_sequential'])==238
    assert int(data['prior_bursts_paired'])==1008
    with (ROOT/'E/ddr/matched/shared/frames.csv').open() as inp:
        rows=[r for r in csv.DictReader(inp) if r['height']=='480' and r['key']=='0']
    assert rows and all(int(r['prior_bursts'])==1008 and int(r['verify_bursts'])==238 for r in rows)
    return dict(scope='Functional RTL paths, dimensions and calculated payloads at 480p30',
                device='LFCPNX-100-9LFG672I',profiles=['E','F','K','H'],sources=sources,
                bytes_per_picture=487424,logical_MB_s=28.758016,verified_MB_s=43.380736,
                cache_bytes=6*56*272,script_sha256=digest(HERE/'draw.py'),
                renderer=str(SK/'scripts/art.py'),icons_sha256=digest(ASSETS/'icons.svg'))
class Diagram(Drawing):
    def __init__(self,ddr):
        super().__init__()
        self.ddr=ddr
        self.first,self.second='KH' if ddr else 'EF'
        self.title=('Board LPDDR4 holds two reference slots' if ddr else 'On-chip RAM holds one reference picture')
        icons=(ASSETS/'icons.svg').read_text()
        self.add(icons[icons.index('<defs>'):icons.index('</defs>')+7])
        self.rect(0,0,W,H,BG)
    def arrow(self,points,c=NOTE,dash=False):
        a,b=points[-2],points[-1]
        angle=round(math.degrees(math.atan2(b[1]-a[1],b[0]-a[0])))
        shape='M'+' L'.join(' '.join(str(t) for t in p) for p in points)
        style=' stroke-dasharray="9 8"' if dash else ''
        self.add(f'<path d="{shape}" fill="none" stroke="{c}" stroke-width="3.5" stroke-linejoin="round"{style}/>')
        self.add(f'<path transform="translate({b[0]} {b[1]}) rotate({angle})" d="M-13 -8 L0 0 L-13 8" fill="none" stroke="{c}" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>')
    def card(self,x,y,w,h,title,lines,ink,bg,icon=None):
        self.rect(x,y,w,h,bg,14)
        self.txt(x+20,y+40,title,26,ink,fit=w-(85 if icon else 40))
        if icon:self.icon(icon,x+w-36,y+32,29)
        for j,t in enumerate(lines):
            self.txt(x+20,y+80+34*j,t,22,FG if j==0 else NOTE,bold=False,fit=w-40)
    def section(self,x,y,w,caption):
        self.mono(x,y,caption,19,BLUE,fit=w)
        self.line(x,y+17,x+w,y+17,GRID,2)
    def value(self,x,y,w,value,caption,color=FG):
        self.txt(x,y,value,25,color,fit=w)
        self.txt(x,y+29,caption,20,NOTE,bold=False,fit=w)
    def header(self):
        self.mono(42,48,'TRANSCODIUM    /    CERTUSPRO-NX    /    AV1 TARGET 800 kb/s',22,TEAL)
        self.mono(W-42,48,f'RTL ARCHITECTURE     {self.first} + {self.second}',22,BLUE,'end')
        self.txt(40,109,self.title,47,FG)
        self.txt(42,153,'Native 854 × 480 I420   ·   30 fps   ·   Baseline key every 30 pictures   ·   Tuned interval up to 90 with early refresh   ·   No FPGA scaling',25,NOTE,bold=False,fit=W-84)
        self.add('<rect x="289" y="187" width="1342" height="750" rx="22" fill="'+OUTER+'" stroke="'+GRID+'" stroke-width="2"/>')
        self.mono(320,228,'LFCPNX-100-9LFG672I',21,TEAL)
        self.mono(1598,228,'DMA 250 MHz    /    CODEC 83⅓ MHz'+('    /    AXI 83⅓ MHz    /    APB 62.5 MHz' if self.ddr else ''),20,NOTE,'end')
    def codec(self):
        y=256
        self.card(38,y,210,144,'Host input',['Native pixels','Morton order'],BLUE,PORT,'host')
        self.card(320,y,350,144,'PCIe input',['DMA and stream FIFO','16-block source ring'],BLUE,PORT,'pcie')
        self.card(748,y,376,144,'AV1 block encoder',['Predict, DCT and quantize','Code residuals or skip'],GOLD,CORE,'forward')
        self.card(1201,y,398,144,'Tile and status',['Entropy-coded tile','128-bit reconstruction check'],GOLD,CORE,'tile')
        self.card(1672,y,210,144,'Host output',['Add headers','Pack AV1 OBUs'],BLUE,PORT,'host')
        for x1,x2,c in [(248,316,BLUE),(670,744,TEAL),(1124,1197,GOLD),(1599,1668,BLUE)]:
            self.arrow([(x1,327),(x2,327)],c)
        self.arrow([(494,400),(494,475)],TEAL)
        self.txt(510,446,self.second+' source luma',21,TEAL,bold=False)
        self.arrow([(820,479),(820,405)],TEAL)
        self.txt(837,446,'Prediction',21,TEAL,bold=False)
        self.arrow([(1058,400),(1058,439),(1372,439),(1372,475)],GOLD)
        self.txt(1215,425,'Quantized levels',19,GOLD,'middle',False)
        self.arrow([(1555,479),(1555,405)],BLUE)
        self.txt(1538,446,'Check',20,BLUE,'end',False)
        self.rect(320,479,720,190,INPUT,15)
        self.txt(341,518,'Inter prediction',26,TEAL)
        self.mono(1017,516,'16 × 16 BLOCKS',19,TEAL,'end')
        for y,k,desc in [(537,self.first,'Use the same position in the previous picture.'),
                         (580,self.second,'Score nine positions by SAD at 16-pixel offsets.')]:
            self.rect(341,y,34,32,TEAL,6)
            self.mono(358,y+24,k,23,BG,'middle')
            self.txt(392,y+24,desc,22,FG,bold=False,fit=625)
        self.txt(392,646,'Cache six rows × 56 blocks in 12 banks at 480p.',21,NOTE,bold=False,fit=625)
        self.arrow([(1040,575),(1116,575)],TEAL)
        self.card(1120,479,479,190,'Reconstruction',['Inverse DCT, then add prediction','Clip the reconstructed samples','Write 17 × 128 bits per block'],GOLD,CORE,'inverse')
        self.arrow([(512,753),(512,674)],VIOLET)
        self.txt(529,717,'Read LAST',21,VIOLET,bold=False)
        if self.ddr:
            self.arrow([(1361,669),(1361,701),(935,701),(935,748)],GOLD)
            self.txt(1145,732,'New picture',21,GOLD,'middle',False)
        else:
            self.arrow([(1361,669),(1361,748)],GOLD)
            self.txt(1341,717,'Replace after use',21,GOLD,'end',False)
    def storage(self):
        if self.ddr:
            self.card(320,753,675,157,'AXI burst scheduler',
                      ['256-bit transfers, up to 64 beats per burst','Split at 4 KiB boundaries and verify every write'],VIOLET,MEM,'memory')
            self.card(1080,753,519,157,'LPDDR4 controller and PHY',
                      ['Wait for PLL lock and training','32-bit DRAM bus at 533⅓ MHz nominal'],VIOLET,MEM,'chip')
            self.card(1672,753,210,157,'U6 DRAM',['2 × 4 MiB slots','Swap on commit'],VIOLET,MEM,'memory')
            for start,end in [(995,1080),(1599,1672)]:
                self.arrow([(start,813),(end-4,813)],GOLD)
                self.arrow([(end,857),(start+4,857)],VIOLET)
        else:
            self.rect(320,753,1279,157,MEM,15)
            self.txt(341,795,'In-place LAST storage',26,VIOLET)
            self.icon('memory',1559,789,34)
            self.line(960,810,960,891,'#685e83')
            self.txt(341,838,'Even blocks in large RAM',23,FG)
            self.txt(341,878,'Four SP512K blocks in parallel, 32 bits each',22,NOTE,bold=False)
            self.txt(993,838,'Odd blocks in embedded RAM',23,FG)
            self.txt(993,878,'30 banks of 512 × 128 bits, four EBRs per bank',22,NOTE,bold=False,fit=580)
            self.section(1673,763,208,'WRITE ORDER')
            self.txt(1673,814,'Keep old pixels',21,FG,bold=False)
            self.txt(1673,846,'until prediction',21,FG,bold=False)
            self.txt(1673,878,'has used them.',21,FG,bold=False)
    def sidebar(self):
        self.section(40,485,209,'PCIe PER FRAME')
        self.value(40,548,210,'3,133,440 B','Input with padding')
        self.value(40,640,210,'524,288 B','Output envelope')
        self.value(40,732,210,'0 B','Reference pixels',TEAL)
        self.line(40,791,249,791,GRID,2)
        self.mono(40,830,'SOURCE RING · SDP',19,BLUE)
        self.txt(40,865,'4 simple dual-port',21,FG,bold=False,fit=209)
        self.txt(40,899,'RAMs · 256 × 32 bits',20,NOTE,bold=False,fit=209)
        self.section(1673,485,208,'480p LAYOUT')
        self.value(1673,548,208,'896 × 512','Coded picture')
        self.value(1673,640,208,'1,792 blocks','272 B per block')
    def totals(self):
        self.mono(43,984,'REFERENCE TRAFFIC    /    480p30    /    ONE KEY EVERY 30 PICTURES',21,TEAL)
        self.mono(1877,984,'KEYS SKIP PRIOR READS',20,NOTE,'end')
        self.line(42,1003,1878,1003,GRID,2)
        if self.ddr:
            metrics=[('487,424 B','One reconstructed picture'),
                     ('238 / 1,008', 'K / H read bursts per inter picture'),
                     ('238 + 238','Write and readback bursts per frame'),
                     ('43.381 MB/s','AXI traffic including readback')]
        else:
            metrics=[('487,424 B','One reconstructed picture'),
                     ('30,464 words','One 128-bit read or write pass'),
                     ('91,392 B','F cache payload at six full rows'),
                     ('28.758 MB/s','LAST reads and replacements')]
        for j,(n,t) in enumerate(metrics):
            start=42+466*j
            self.txt(start,1050,n,32,TEAL if j==3 else FG)
            self.txt(start,1083,t,21,NOTE,bold=False,fit=436)
        note=('Readback adds 14.623 MB/s to 28.758 MB/s of reference data. The board counts 32-byte AXI beats after training.' if self.ddr else
              'The motion cache retains overlapping rows as the stripe advances. Reference traffic excludes local cache reads for search.')
        self.txt(42,1140,note,22,NOTE,bold=False,fit=1834)
    def build(self):
        self.header();self.codec();self.storage();self.sidebar();self.totals()
def main():
    metadata=check()
    metadata['outputs']={}
    for name,ddr in [('onchip',False),('lpddr4',True)]:
        art=Diagram(ddr)
        art.build()
        with tempfile.TemporaryDirectory(dir=HERE) as t:
            render(art,Path(t)/name,W,H,art.title,metadata['scope'])
            for p in Path(t).iterdir():
                p.replace(HERE/p.name)
                metadata['outputs'][p.name]=digest(HERE/p.name)
    (HERE/'manifest.json').write_text(json.dumps(metadata,indent=2)+'\n')
if __name__=='__main__':main()
