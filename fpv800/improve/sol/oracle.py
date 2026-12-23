"""Port the independent full-frame spatial oracle to the two new candidate sets."""
from prepare import HERE,ROOT,copy
from pathlib import Path
from hashlib import sha256
import sys
from stage import HASH,stage,sub

def prepare(n):
    if n==15:
        from fine import stage as insert,BASE as wanted
    else:
        assert n==11
        insert=stage;wanted=HASH
    p=HERE/'build'/f'oracle{n}'
    p.mkdir(parents=True,exist_ok=True)
    copy('F',list(wanted),p)
    insert(p)
    model=HERE/'build'/f'F{n}'/'sources.sha256'
    assert sha256((p/'aligned_sad.sv').read_bytes()).hexdigest()+'  aligned_sad.sv' in model.read_text()
    src=ROOT/'next/sol'
    top=(src/'selector.sv').read_text()
    (p/'selector.sv').write_text(sub(top,'[8:0] legal',f'[{n-1}:0] legal'))
    s=(src/'selector.cpp').read_text()
    for a,b in [
        ('votes[9]','votes[15]'),
        ('seen[9]',f'seen[{n}]'),
        ('sums[9]={},which=rng()%9;',f'sums[{n}]={{}},which=rng()%{n};'),
        ('j<144',f'j<{n*16}'),
        ('i<=8;i++)if(mask',f'i<{n};i++)if(mask'),
        ('160,165,169',f'{n*16+16},{n*16+21},{n*16+25}'),
        ('const int ox[]={0,-1,1,0,0,-1,1,-1,1},oy[]={0,0,0,-1,1,-1,-1,1,1};',
         'const int ox[]={0,-16,16,0,0,-16,16,-16,16,-32,32,-4,4,-8,8},oy[]={0,0,0,-16,16,-16,-16,16,16,0,0,0,0,0,0};'),
        ('3*(dx==2)+3*(dy==2)', '3*(dx>16)+3*(dy>16)+2*(dx>32)'),
        ('            int code=rng()',f'''            const int extra[]={{-32,32,-4,4,-8,8}};
            for(int j=9;j<{n};j++) {{
                int ref=16*x+extra[j-9];
                if(visible && ref>=0 && ref+width<=w)mask|=1<<j;
            }}
            int code=rng()''')]:
        s=sub(s,a,b)
    (p/'selector.cpp').write_text(s)
if __name__=='__main__':prepare(int(sys.argv[1]))
