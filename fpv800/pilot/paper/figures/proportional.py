"""CertusPro comparison built with the FPGA diagram skill's vector renderer.
Run after usage.py. The same mapped area is used for both images in all editions.
"""
import json, os, math, re, sys, tempfile
from pathlib import Path
from xml.etree import ElementTree as ET
HERE=Path(__file__).resolve().parent
SK=Path(os.getenv('FPGA_DIAGRAMS',Path.home()/'.codex/skills/fpga-diagrams'))
sys.path.insert(0,str(SK/'scripts'))
from compare import Drawing,ASSETS,render
from art import width,SANS
data=json.loads((HERE/'utilization.json').read_text())
W=1260
AREA=2.75
layout=[
# id, title, icon, color, center x, center y, width per solution
 ('platform','PCIe + platform','pcie',0,137,168,142),
 ('source','Input + control','source',1,327,168,86),
 ('worker','Predict + reconstruct','inverse',2,556,168,226),
 ('math','DCT + quantize','forward',2,824,168,185),
 ('syntax','Queue + entropy','tile',2,1070,168,163),
 ('cache','Search cache + SAD','state',3,489,320,157),
 ('backing','Reference RAM','memory',3,750,320,142),
 ('ddr','LPDDR4 controller','memory',3,1064,320,284)]
class Sheet(Drawing):
    def __init__(self,light):
        super().__init__()
        self.light=light
        if light:
            self.bg,self.ink,self.muted,self.rule=('#ffffff','#102639','#334b60','#c2ced8')
            self.fg=['#13497a','#035f59','#75400f','#4a3889']
            self.fill=['#b7d9f7','#9ee4da','#ffdb9d','#d6c8f7']
        else:
            self.bg,self.ink,self.muted,self.rule=('#0b1422','#f2f7ff','#bdcde0','#30435b')
            self.fg=['#9ed2ff','#6ce7d4','#ffd39a','#d1bbff']
            self.fill=['#20456c','#10554f','#614019','#453768']
        icons=(ASSETS/'icons.svg').read_text()
        icons=icons[icons.index('<defs>'):icons.index('</defs>')+7]
        self.add(re.sub(r'rgb\([^)]+\)',self.ink,icons))
    def label(self,x,y,s,size=20,color=None,anchor='middle',bold=True,maxw=999):
        needed=width(s,size,SANS,bold)
        if needed>maxw: size*=maxw/needed
        assert size>=17.25,(s,size)
        self.txt(x,y,s,size,color or self.ink,anchor,bold)
    def panel(self,a,dy):
        self.group(0,dy)
        isH=a=='H'
        d=data[a];block={k:v[:] for k,v in d['blocks'].items()}
        block['source']=[x+y for x,y in zip(block['source'],block.pop('control'))]
        assert [sum(col) for col in zip(*block.values())]==d['use']
        p=self.label;f=self.fg
        self.rect(12,7,7,31,f[3 if isH else 1])
        p(31,31,('B   /   LPDDR4' if isH else 'A   /   On-chip memory'),27,self.ink,'start')
        p(626,30,('H · radio3' if isH else 'F · radio7'),21,self.muted)
        lut=d['use'][0];cap=d['capacity'][0]
        p(W-16,30,f'{lut:,} of {cap:,} LUT4   ·   {100*lut/cap:.1f}%',24,f[3 if isH else 1],'end')
        self.line(12,49,W-12,49,self.rule,1.7)
        boxes={}
        for k,name,icon,c,x,y,w in layout:
            v=block[k][0]
            if not v: continue
            if isH and k=='backing':name='AXI + staging'
            h=v*AREA/w
            self.add(f'<g id="{a}-{k}" data-luts="{v}" data-ebrs="{block[k][2]}">')
            self.rect(x-w/2,y-h/2,w,h,self.fill[c])
            self.icon(icon,x,y,min(44,h*.70))
            self.end()
            boxes[k]=(x-w/2,x+w/2,y-h/2,y+h/2)
            line=77 if y<200 else 403
            p(x,line,name,20,f[c],maxw=240 if k=='worker' else 218)
            p(x,line+24,f'{v:,}  ·  {100*v/cap:.1f}%',19,bold=False)
        def arrow(pts,col,dash=False): self.arrow(pts,f[col],dash)
        p(8,153,'I420',18,self.muted,'start')
        p(W-7,153,'Tile',18,self.muted,'end')
        arrow([(7,168),(boxes['platform'][0],168)],0)
        for left,right,c in [('platform','source',0),('source','worker',1),('worker','math',2),('math','syntax',2)]:
            arrow([(boxes[left][1],168),(boxes[right][0],168)],c)
        arrow([(boxes['syntax'][1],168),(W-9,168)],0)
        arrow([(824,boxes['math'][3]),(824,237),(634,237),(634,boxes['worker'][3])],2)
        p(839,242,'Inverse transform',18,f[2],'start',False)
        arrow([(489,boxes['cache'][2]),(489,boxes['worker'][3])],3,True)
        p(474,254,'Predictor',18,f[3],'end',False)
        arrow([(560,boxes['worker'][3]),(560,263),(736,263),(736,boxes['backing'][2])],3)
        p(648,257,'Write',18,f[3],bold=False)
        arrow([(boxes['backing'][0],320),(boxes['cache'][1],320)],3,True)
        p(624,309,'LAST',18,f[3])
        if isH:
            arrow([(boxes['backing'][1],306),(boxes['ddr'][0],306)],3)
            arrow([(boxes['ddr'][0],334),(boxes['backing'][1],334)],3,True)
            p(872,292,'AXI',18,f[3])
        else:
            self.line(927,283,927,379,self.rule,3)
            p(944,305,'Local reference store',21,f[3],'start')
            p(944,335,'120 EBR + 4 LRAM',20,self.ink,'start',False)
            p(944,364,'Read before overwrite',19,self.muted,'start',False)
        p(19,294,'Reference path',21,f[3],'start')
        p(19,326,'Two 476 KiB LPDDR4 slots' if isH else 'One 476 KiB on-chip slot',20,self.ink,'start',False)
        p(19,355,'Read back, then swap slots' if isH else 'Preserve rows still in use',19,self.muted,'start',False)
        p(19,398,'Cache and predictor',19,self.ink,'start')
        p(19,423,'49 EBR  ·  11 positions',19,self.muted,'start',False)
        self.line(12,443,W-12,443,self.rule,1.7)
        for i,(name,u,cap) in enumerate(zip(('LUT4','Slice FF','EBR','LRAM'),d['use'],d['capacity'])):
            x=18+312*i; w=284
            col=f[[1,0,3,3][i]]
            p(x,471,name,20,self.ink,'start')
            p(x+w,471,f'{u:,} / {cap:,}',20,self.ink,'end',False)
            self.rect(x,486,w,10,self.rule)
            self.rect(x,486,w*u/cap,10,col)
            p(x,522,f'{100*u/cap:.1f}% used',18,col,'start',False)
            p(x+w,522,f'{cap-u:,} free',18,self.muted,'end',False)
        self.end()
    def sheet(self):
        h=1196
        self.parts.insert(0,f'<rect width="{W}" height="{h}" fill="{self.bg}"/>')
        p=self.label
        p(14,27,'CertusPro-NX   /   AV1 at 480p30',23,self.ink,'start')
        p(W-15,27,'Area ∝ mapped LUT4   ·   Percentages use device capacity',19,self.muted,'end',False)
        self.panel('F',46)
        self.line(12,589,W-12,589,self.muted,2.2)
        self.panel('H',604)
        self.line(12,1148,W-12,1148,self.rule,2)
        p(14,1180,'LPDDR4 adds 12,019 LUT4 and frees 51 EBR + 4 LRAM',20,self.ink,'start')
        p(W-15,1180,'Dashed arrows read the previous picture',19,self.muted,'end',False)
        return h

def validate(path):
    root=ET.parse(path)
    seen={}
    for group in root.findall('.//{*}g[@data-luts]'):
        rect=group.find('{*}rect')
        v=int(group.get('data-luts'))
        a,k=group.get('id').split('-')
        expected=data[a]['blocks'][k][0]+(data[a]['blocks']['control'][0] if k=='source' else 0)
        assert v==expected
        assert math.isclose(float(rect.get('width'))*float(rect.get('height')),v*AREA,rel_tol=1e-12)
        seen[a]=seen.get(a,0)+v
    assert seen=={a:d['use'][0] for a,d in data.items()}
    print('Verified',seen,'at',AREA,'square units per LUT4')

if __name__=='__main__':
    for light in (True,False):
        drawing=Sheet(light)
        h=drawing.sheet()
        name='utilization-print' if light else 'utilization'
        with tempfile.TemporaryDirectory(dir=HERE) as tmp:
            stem=Path(tmp)/name
            render(drawing,stem,W,h,'AV1 at 480p30 on CertusPro-NX','Mapped LUT4 areas share one scale. EBR and LRAM bars use the device capacities. Both mapped totals match place and route.',scale=2)
            validate(stem.with_suffix('.svg'))
            for f in Path(tmp).iterdir(): f.replace(HERE/f.name)

