"""Stage H11's production RTL and the existing independently checked AXI test port."""
from pathlib import Path
import hashlib,sys,shutil,json,importlib.util
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
OLD=ROOT/'improve/sol'
BASE=ROOT/'H/build/map_stretch'
CAD=ROOT/'improve/cad/H/stretch'
sys.path.insert(0,str(OLD))
import hmodel
spec=importlib.util.spec_from_file_location('pilot_stage',ROOT/'pilot/sol/stage.py')
patch=importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def copy(arch,files,path):
    assert arch=='H' and path.resolve()==HERE/'build/H11/rtl'
    man={name:h for h,name in (s.split() for s in (BASE/'inputs.sha256').read_text().splitlines())}
    expected=json.loads((CAD/'candidate.json').read_text())['expected']
    for name in files:
        file=BASE/'inputs'/name
        key='inputs/'+name
        assert sha(file)==man[key]==expected[key]==sha(CAD/'rtl'/name)
        shutil.copyfile(file,path/name)
def stage(path):
    new=patch.stage(path)
    for name in ('ingress_pair.sv','last_stream.sv'):
        expected=(BASE/'inputs'/name).read_text()
        if name=='ingress_pair.sv':expected=expected.replace("budget<=16'd3269; step_q12<=16'd7163","budget<=16'd3186; step_q12<=16'd7163")
        else:expected=expected.replace("16'd4894","16'd4547").replace("16'd6023","16'd5728")
        assert (path/name).read_text()==expected and new[name]==sha(path/name)
    return new
if __name__=='__main__':
    assert __debug__
    hmodel.HERE=HERE
    hmodel.copy=copy
    hmodel.stage=stage
    hmodel.prepare('H11')
    d=HERE/'build/H11'
    top=d/'fast.sv'
    s=top.read_text()
    assert s.count('module fast(')==1 and s.count('endmodule')==1
    old='module fast('
    top.write_text(s.replace(old,old+'''
    output wire aq_fire,
    output wire [15:0] step, target_budget, aq_tap,
    output wire [27:0] final_target,''').replace('endmodule','''    assign step=dut.step_q12;
    assign target_budget=dut.budget;
    assign aq_fire=dut.lane.encoder.dispatch && dut.lane.encoder.queue_ready;
    assign aq_tap=dut.lane.encoder.aq_step;
    assign final_target=dut.lane.encoder.target;
endmodule'''))
    driver=d/'driver.cpp'
    s=driver.read_text()
    assert s.count('    dram.finish();')==1
    s=s.replace('    bool done=false;','    bool done=false; U aq_count=0,aq_sum=0,peak_target=0;')
    s=s.replace('        dram.pre();',"""        dram.pre();
        peak_target=max(peak_target,U(d.final_target));
        if(d.aq_fire) {
            int i=aq_count++;
            int x=(i/16)%14*4+(i&1)+((i>>1)&2);
            int y=i/(14*16)*4+((i>>1)&1)+((i>>2)&2);
            bool pad=x>=54||y>=30;
            bool center=x>=8 && x<48 && y>=8 && y<24;
            unsigned expected=(fid>>40&15)==15 ? (pad?1024:center?12288:4547) : (center?9216:5728);
            require(expected==d.aq_tap,"unexpected AQ increment");
            aq_sum+=d.aq_tap;
        }""")
    driver.write_text(s.replace('    dram.finish();','''    dram.finish();
    require(d.step==7163 && d.target_budget==3186,"wrong profile");
    require(aq_count==1792 && peak_target==aq_sum,"wrong cumulative budget");
    fprintf(stderr,"BUDGET %llx step %u budget %u target %u\\n",fid,d.step,d.target_budget,peak_target);'''))
    rec={str(p.relative_to(ROOT)):sha(p) for p in (BASE/'inputs.sha256',CAD/'candidate.json',ROOT/'pilot/sol/stage.py',
            OLD/'prepare.py',OLD/'hmodel.py',OLD/'stage.py',ROOT/'duel/terra/fast/driver.cpp',ROOT/'E/ddr/matched/build/shared-H/verify/port.hpp',Path(__file__))}
    (HERE/'provenance.json').write_text(json.dumps(rec,indent=1)+'\n')
