"""Stage the fixed E/skip design with a linear 540p-capable on-chip LAST."""
from pathlib import Path
from hashlib import sha256
import shutil
import json

HERE=Path(__file__).resolve().parent
E=HERE.parent/'E'
DEST=HERE/'build/staged'
BASELINE='6076ef5d08695f1ca122872fc41950df811221308ba9efe8b5e209c6c3b85c79'
def digest(p):
    return sha256(p.read_bytes()).hexdigest()
def sub(s,old,new):
    if s.count(old)!=1:
        raise ValueError(f'expected one {old!r}')
    return s.replace(old,new)

def stage():
    manifest=E/'build/map/inputs.sha256'
    if digest(manifest)!=BASELINE:
        raise ValueError('E baseline manifest changed')
    source=E/'build/staged'
    old={}
    for line in manifest.read_text().splitlines():
        sha,name=line.split()
        item=manifest.parent/name
        if digest(item)!=sha:
            raise ValueError(f'changed map input {name}')
        if name.endswith('.sv') and item.name not in ('pcie_ep.sv','pll_250.sv'):
            if digest(source/'rtl'/item.name)!=sha:
                raise ValueError(f'changed E source {name}')
            old[item.name]=sha
    for part in ['rtl','fpga']:
        shutil.copytree(source/part,DEST/part,dirs_exist_ok=True)
    rtl=DEST/'rtl'
    if not set((rtl/'rtl.f').read_text().splitlines()).issubset(old):
        raise ValueError('new E dependency')
    shutil.copyfile(HERE/'last_ram.sv',rtl/'last_ram.sv')
    p=rtl/'strip_store.sv'
    s=sub(p.read_text(),'input logic [10:0] pixel_x, pixel_y,','input logic [10:0] pixel_x,\n    input logic [12:0] pixel_y,')
    s=sub(s,'pixel_y != filled[10:0]','pixel_y != filled')
    p.write_text(s)
    p=rtl/'ingress_pair.sv'
    s=sub(p.read_text(),'logic have_last,last_size,coding;', 'logic have_last,coding;\n    logic [1:0] last_size;')
    s=sub(s,'.small_frame(!id[56])','.geometry(id[57:56])')
    s=sub(s,'.pixel_y(blk[10:0])','.pixel_y(blk)')
    s=sub(s,'last_size != frame_id[56]','last_size != frame_id[57:56]')
    s=sub(s,'last_size <= id[56]','last_size <= id[57:56]')
    budget=100000//30-64
    step=((budget-135)*4096+1080)//2160
    s=sub(s,"                    5'd8:",f"""                    5'd2: begin sb_x_last<=5'd14; sb_y_last<=5'd8; blocks<=13'd2160; budget<=16'd{budget}; step_q12<=16'd{step}; end
                    5'd8:""")
    p.write_text(s)
    changes={name:digest(rtl/name) for name,h in old.items() if digest(rtl/name)!=h}
    if set(changes)!={'last_ram.sv','strip_store.sv','ingress_pair.sv'}:
        raise ValueError('unexpected J sources')
    info=dict(arch='J',baseline=BASELINE,changes=changes,profile=2,width=960,height=540,
              blocks=2160,words=36720,bytes_each_direction=587520,step_q12=step,tile_budget=budget)
    (HERE/'build/generation.json').write_text(json.dumps(info,indent=2)+'\n')
    print(json.dumps(info))

if __name__=='__main__':
    stage()
