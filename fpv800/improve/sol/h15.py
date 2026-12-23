"""H15 uses H11's instrumented real ingress and the same AXI model."""
from prepare import codec,copy,ROOT,HERE
from stage import sub
from fine import stage
from hashlib import sha256
import shutil

a=HERE/'build/H11'
b=HERE/'build/H15'
d=b/'rtl'
d.mkdir(parents=True,exist_ok=True)
files=codec()+['ingress_pair.sv','motion_axi.sv','stream_cdc.sv']
copy('H',files,d)
print(stage(d))
(d/'core.f').write_text('\n'.join(files)+'\n')
for f in ['port.hpp','fast.sv','driver.cpp']:
    assert sha256((a/f).read_bytes()).hexdigest()+'  ../'+f in (a/'sources.sha256').read_text()
    shutil.copy(a/f,b/f)
s=(b/'driver.cpp').read_text()
s=sub(s,'nvec=11','nvec=15')
s=sub(s,'int dx[]={0,-1,1,0,0,-1,1,-1,1,-2,2}, dy[]={0,0,0,-1,1,-1,-1,1,1,0,0};',
        'int dx[]={0,-4,4,0,0,-4,4,-4,4,-8,8,-1,1,-2,2}, dy[]={0,0,0,-1,1,-1,-1,1,1,0,0,0,0,0,0};')
s=sub(s,'ref_block=0;', 'ref_block=0,pick[4]={};')
s=sub(s,'int rx=x+dx[v]', 'if(v>=11)pick[v-11]++;\n                int rx=4*x+dx[v]')
s=sub(s,'rx*16+min','rx*4+min')
s=sub(s,'ref_block=block(rx,ry);','ref_block=ry*224+rx;')
s=sub(s,'require(old.at(ref_block*17+read%17)==get<4>(d.rd_data),"old neighbour");',"""int sx=(ref_block%224)*4,sy=ref_block/224;
            V expected{};
            if(read%17==16){
                for(int j=0;j<4;j++) {
                    int x=sx+4*j, lane=x%16/4;
                    V uv=old.at(17*block(x/16,sy)+16);
                    U strip=(uv[lane/2]>>(16*(lane%2)))&65535;
                    expected[j/2]|=strip<<(16*(j%2));
                }
            }else{
                int x=sx+read%17;
                expected=old.at(17*block(x/16,sy)+x%16);
            }
            require(expected==get<4>(d.rd_data),"old neighbour");""")
s=sub(s,'left32 %u right32 %u columns', 'left32 %u right32 %u left4 %u right4 %u left8 %u right8 %u columns')
s=sub(s,'fid,left,right,columns,cdf);','fid,left,right,pick[0],pick[1],pick[2],pick[3],columns,cdf);')
(b/'driver.cpp').write_text(s)
