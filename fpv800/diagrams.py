"""Draw both mapped architectures using the local FPGA diagrams renderer."""
import sys, json, re, os, hashlib
from pathlib import Path
sk=Path.home()/'.codex/skills/fpga-diagrams'
sys.path.insert(0,str(sk/'scripts'))
import compare as c
from art import LABELS
LABELS.update(lut='LUT4',ff='Slice registers',bram='EBR',uram='LRAM',dsp='MULT9')
def panel(a):
    b=a=='B'
    base=Path(a)/'build'/('map2' if b else 'map')/'certuspro-nx/impl'
    files=[base/'dual_impl_map.hrr',base/'dual_impl.mrp']
    hr,mr=[p.read_text() for p in files]
    def count(key):
        found=re.findall(r'Number of '+key+r':\s+(\d+) out of (\d+)',mr)
        assert len(found)==1
        return list(map(int,found[0]))
    use={k:count(key) for k,key in zip(['lut','ff','bram','uram','dsp'],['LUT4s',r'SLICE\s+registers','Block RAMs','Large RAMs','MULT9'])}
    total=use['lut'][0]
    lut={}
    for item in hr.split('Instance path: ')[1:]:
        path=item.splitlines()[0].split('/encode/')[-1]
        m=re.search(r'\bLUT4\s+(\d+)\s+',item)
        if m:lut[path]=int(m[1])
    assert total==lut['bridge_top_x4']
    lane='encoders/'+('' if b else 'pair/')+'lane/'
    core=lane+'encoder/'
    buf=lut['encoders/source' if b else lane+'fifo']
    dma=total-lut['encoders']-lut['results']-lut['upper_queue']
    fwd=lut[lane+'arithmetic']
    prediction=lut[core+'worker']
    syntax=lut[core+'syntax']+lut[core+'queue']
    ctrl=lut[lane+'encoder']-prediction-syntax
    other=total-dma-buf-ctrl-fwd-prediction-syntax
    return dict(label='B   /   EXTERNAL LAST' if b else 'A   /   ON-CHIP ONLY',
        variant='One key per second   ·   Reconstructed reference in host DRAM' if b else 'Intra only   ·   Block buffer and spatial prediction state on chip',
        title='Native I420  →  LAST prediction  →  AV1' if b else 'Native I420  →  DC prediction  →  AV1',
        evidence='LFCPNX-100   /   Radiant map   /   '+str(base.parent.parent)+'   ·   '+('LAST returns through the existing PCIe path. Host memory is outside the LUT totals.' if b else 'No frame store or scaler. The PCIe group includes platform logic and the unused split interface.'),
        source=['Host','Native I420','Gen3 ×4'],sink=['Host','Tile + LAST' if b else 'AV1 tile','OBU wrap'],
        groups=['PCIe & INPUT','TRANSCODIUM   /   Q160','RETURN PATH'],use=use,
        left=[['dma','PCIe + platform',dma,'pcie','250 MHz'],['store','Block buffer',buf,'state','16 blocks']],
        upper=[['pred','LAST + residual' if b else 'DC + residual',prediction,'inverse'],['math','DCT, quantize, inverse',fwd,'forward']],
        lower=[['control','Rate + scheduling',ctrl,'quant'],['syntax','Queue + entropy',syntax,'tile']],
        right=[['return','Reference + output' if b else 'Mux + output',other,'memory' if b else 'pcie','Segmented LPC7' if b else 'Single LPC7 request']],
        links=[['dma','store'],['store','pred','16 × 16'],['pred','math'],['math','syntax','Levels'],['control','syntax'],['syntax','return','Tile']]+([['return','pred','Host DRAM   /   next LAST']] if b else []),
        sources={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in files})
if __name__=='__main__':
    path=Path(sys.argv[1]);path.mkdir(exist_ok=True,parents=True)
    m=path/'architecture.json'
    m.write_text(json.dumps(dict(panels=[panel(k) for k in 'AB']),indent=2))
    sys.argv=['compare.py',str(m),str(path/'architecture')]
    c.main()
