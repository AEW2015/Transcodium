"""Add test-only ports and counters to the frozen joint Verilator harness."""
from pathlib import Path
import hashlib,shutil
from stage import HERE,one
prior=HERE/'build/joint'
out=HERE/'build/paired'
out.mkdir(parents=True,exist_ok=True)
shutil.copytree(prior/'rtl',out/'rtl',dirs_exist_ok=True)
for line in (prior/'sources.sha256').read_text().splitlines():
    digest,name=line.split()
    if name.startswith('..'):continue
    assert hashlib.sha256((out/'rtl'/name).read_bytes()).hexdigest()==digest
s=(prior/'core.sv').read_text()
s=one(s,' output logic [3:0] pressure,',''' output logic [3:0] pressure,
 output logic column_done,
 output logic [3:0] col_id,
 output logic [15:0] raw_sad, threshold,
 output logic [8:0] allowed,
 output logic [13:0] price,''')
s=one(s,' assign search_column=', ''' assign column_done=`S.valid[5] && `S.ret_col==15;
 assign col_id=`S.ret_id;
 assign raw_sad=`S.subtotal;
 assign price=`S.price5;
 assign allowed=`S.mask;
 assign threshold=`S.threshold;
 assign search_column=''')
(out/'core.sv').write_text(s)
s=(prior/'driver.cpp').read_text()
s=one(s,'        int current=-1;', '''        int current=-1;
        Bytes choices;
        unsigned seen=0,raw[9]={},penalty[9]={},reordered=0,changed=0,changed5=0;
        unsigned tozero=0,tonearest=0,tonew=0,fromnew=0;''')
s=one(s,'            if(d.search) {','''            if(d.column_done){
                if(d.col_id!=seen%9)return 20;
                seen++;
                raw[d.col_id]=d.raw_sad;
                penalty[d.col_id]=d.price;
            }
            if(d.search) {''')
s=one(s,'                counts[c]++;','''                if(seen!=9*searches)return 21;
                choices.push_back((p<<4)|x);
                unsigned raw_min=0,priced_min=0;
                int near=(d.search_record>>8)&1, two=(d.search_record>>9)&1;
                for(int a=0;a<9;a++){
                    int dh=abs(xs[a]-xs[p]),dv=abs(ys[a]-ys[p]);
                    int bits=!a?0:a==p?1:6+3*(dh*dv!=0)+3*(dh==2)+3*(dv==2)+!near+two;
                    if(penalty[a]!=bits*d.cost_code*(16+2*d.pressure))return 22;
                    if(!(d.allowed & (1<<a)))continue;
                    if(raw[a]<raw[raw_min]) raw_min=a;
                    if(raw[a]+penalty[a]<raw[priced_min]+penalty[priced_min])priced_min=a;
                }
                int proposed=raw[0]>=raw[priced_min]+penalty[priced_min]+d.threshold?priced_min:0;
                if(x!=proposed)return 23;
                int ungated=raw[0]>=raw[raw_min]+d.threshold?raw_min:0;
                int bx=(d.search_record>>15)&63;
                int plain=raw[0]>=raw[raw_min]+4*16*(bx==53?6:16)?raw_min:0;
                reordered+=raw_min!=priced_min;
                changed5+=plain!=x;
                if(x!=ungated) {
                    changed++;
                    tozero+=x==0;tonearest+=x&&x==p;tonew+=x&&x!=p;
                    fromnew+=ungated&&ungated!=p;
                }
                counts[c]++;''')
s=one(s,'        fprintf(stderr,"\\n");','''        fprintf(stderr,",%u,%u,%u,%u,%u,%u,%u,",reordered,changed,changed5,tozero,tonearest,tonew,fromnew);
        for(auto m:choices)fprintf(stderr,"%02x",unsigned(m));
        fprintf(stderr,"\\n");''')
(out/'driver.cpp').write_text(s)
