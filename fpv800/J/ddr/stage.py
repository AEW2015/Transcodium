"""K keeps G's physical LPDDR4/PCIe wrapper. Add native 540, 720 and 1080 at 30 fps."""
from pathlib import Path
from hashlib import sha256
import argparse
import json
import shutil

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
G=ROOT/'G/build'
BUILD=HERE/'build'
BASELINE='5cb7622d4957648c07e2b8f7e08afc0018b5b76cde05bf484ffb6ae3fad824a2'
SIZES=((640,360),(854,480),(960,540),(1280,720),(1920,1080))

def sha(p):
    return sha256(p.read_bytes()).hexdigest()

def sub(s,a,b):
    if s.count(a)!=1:
        raise ValueError(a)
    return s.replace(a,b)

def stage(rtl,copy=True,sim=False):
    rtl=Path(rtl).resolve()
    if not any(root in rtl.parents for root in (HERE,ROOT/'K')):
        raise ValueError('Use the dedicated K staging tree')
    manifest=G/'map1/inputs.sha256'
    if sha(manifest)!=BASELINE:
        raise ValueError('Unexpected G baseline')
    old={}
    for line in manifest.read_text().splitlines():
        d,n=line.split()
        if sha(manifest.parent/n)!=d:
            raise ValueError('G map source hash '+n)
        if n.endswith('.sv') and Path(n).name not in ('pcie_ep.sv','pll_250.sv'):
            old[Path(n).name]=d
    if copy:
        shutil.copytree(G/'staged/rtl',rtl,dirs_exist_ok=True)
    for name,d in old.items():
        if sha(rtl/name)!=d:
            raise ValueError('Different G staging '+name)
    file=rtl/'strip_store.sv'
    s=sub(file.read_text(),'input logic [10:0] pixel_x, pixel_y,','input logic [10:0] pixel_x,\n    input logic [12:0] pixel_y,')
    s=sub(s,'pixel_y != filled[10:0]','pixel_y != filled')
    file.write_text(s)
    file=rtl/'ingress_pair.sv'
    s=sub(file.read_text(),'logic have_last,last_size,coding;','logic have_last,coding;\n    logic [2:0] last_size;')
    s=sub(s,'frame_id[58:57] == 0 &&',"(frame_id[58:57] == 0 || frame_id[60:56] <= 5'd4) &&")
    s=sub(s,'last_size == frame_id[56]','last_size == frame_id[58:56]')
    s=sub(s,'last_size != frame_id[56]','last_size != frame_id[58:56]')
    s=sub(s,'last_size <= id[56]','last_size <= id[58:56]')
    s=sub(s,'.pixel_y(blk[10:0])','.pixel_y(blk)')
    s=sub(s,"localparam logic [7:0] pad_words = 8'd64;",'''// The largest raster fills the unsplit LPC7 request exactly.
    // End-of-picture then coincides with the last V sample, with no tail.
    wire [7:0] pad_words = id[58:56] == 4 ? 8'd0 : 8'd64;''')
    s=sub(s,'if (blk + 1\'b1 == blocks) state <= PADDING;',"""if (blk + 1'b1 == blocks) begin
                            if (host_last != (id[58:56] == 4)) bad <= 1;
                            state <= host_last ? DRAIN : PADDING;
                        end""")
    table=[]; profiles=[]
    for code,(w,h) in enumerate(SIZES):
        x=(w-1)//64; y=(h-1)//64; count=(x+1)*(y+1)*16
        budget=100000//30-64; step=((budget-135)*4096+count//2)//count
        stride=384 if code==4 else 640
        profiles.append(dict(profile=code,width=w,height=h,blocks=count,step_q12=step,
                             tile_budget=budget,stride=stride,tail=3133440-stride*count,
                             expected_beats=count*17//2,logical_ref_bytes=count*272))
        if code>=2:
            table.append(f"                    5'd{code}: begin sb_x_last<=5'd{x}; sb_y_last<=5'd{y}; blocks<=13'd{count}; budget<=16'd{budget}; step_q12<=16'd{step}; end")
    s=sub(s,"                    5'd8:",'\n'.join(table)+"\n                    5'd8:")
    file.write_text(s)
    if sim:
        # Simulate the AXI transaction layer. The board's PHY and APB
        # initialization stay in the physical file list.
        f=rtl/'rtl.f'
        f.write_text(sub(f.read_text(),'lpddr4_apb_init_debug.sv\nlpddr4_mc.sv\n',''))
    changed={name:sha(rtl/name) for name,d in old.items() if sha(rtl/name)!=d}
    if set(changed)!={'ingress_pair.sv','strip_store.sv'}:
        raise ValueError('unexpected K source changes')
    return dict(arch='K',baseline=BASELINE,sim=sim,changed=changed,profiles=profiles)

def monitor():
    src=ROOT/'E/ddr/matched/build/shared-G/verify'
    dest=BUILD/'verify'
    shutil.copytree(src,dest,dirs_exist_ok=True)
    p=dest/'requester.cpp'
    s=sub(p.read_text(),'((fid>>56)&7)?15232:8160','dram_sim::sizes[(fid>>56)&7]')
    s=sub(s,'((fid>>56)&7)?30464:16320','2*dram_sim::sizes[(fid>>56)&7]')
    s=sub(s,'        current.clear();', '''        current.clear();
        pad=((fid>>56)&7)==4?0:64;''')
    p.write_text(s)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('rtl_directory',nargs='?',default=BUILD/'rtl')
    p.add_argument('--in-place',action='store_true',help='Patch a verified G copy')
    p.add_argument('--sim',action='store_true',help='Generate the requester probe in the test tree')
    a=p.parse_args()
    data=stage(a.rtl_directory,not a.in_place,a.sim)
    if a.sim:
        monitor()
    print(json.dumps(data,indent=2))
