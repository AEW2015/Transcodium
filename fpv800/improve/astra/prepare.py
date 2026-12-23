"""Stage existing cycle-accurate requester testbench with the short geometry."""
from stage import *
import sys
OBS={
 'F': {'probe.sv':'97a58fd0a3085a2a75b1112d16af55a847b324bc3f94824eef5fc368539a7e1d',
       'requester.cpp':'ba482d7541047c06d7868f424317c0a897cce493d158beef44cfa22c2ca45d61'},
 'H': {'probe.sv':'a9077ce9d8b684b9b813da20e5ac2d82b3841e191791378f4a649de2eaa6befe',
       'requester.cpp':'eb2ed2de71457a640c11b83ee2d61d835c7389658d6f081f97792ee197424579',
       'port.hpp':'af234fc571fe6261ed3f690c7782bd190aa0c4367e8eeb4f21285af6c51df3b3'},
}
def copy_checked(src, dest, sha):
    data=src.read_bytes()
    if digest(data)!=sha:
        raise ValueError('unexpected source '+str(src))
    dest.write_bytes(data)


def prepare(folder,arch,pad):
    if arch not in BASE or folder.parent!=HERE or not folder.name.startswith('sim.'):
        raise ValueError('expected private sim directory')
    original=INPUT[arch]
    obs=ROOT/arch/('verify' if arch=='F' else 'build/sim-dma/verify')
    baseline=ROOT/'again/astra'/(arch+'_p6')/'inputs.sha256'
    if digest(baseline.read_bytes())!={'F':'b66f6e88342a41a4b529022be7042c3dfc61b6f84d207592d141fbd38d135ed9',
                                     'H':'f14036494634ed8dc145d0dcc6720d25158142fa844c47d430930735f87e6fd8'}[arch]:
        raise ValueError('P6 simulation manifest changed')
    g=layout(pad)
    for line in baseline.read_text().splitlines():
        h,n=line.split()
        if n=='rtl.f':
            names=[x for x in (original/'sources.f').read_text().splitlines()[8:]
                   if x not in ('lpddr4_mc.sv','lpddr4_apb_init_debug.sv')]
            data=('\n'.join(names)+'\n').encode()
        elif n=='pilot_scaler.sv':
            data=(ROOT/'F/build/staged/rtl'/n).read_bytes()
        elif n in OBS[arch]:
            data=(obs/n).read_bytes()
            if digest(data)!=OBS[arch][n]:raise ValueError('test source changed '+n)
            if n=='requester.cpp':
                text=edit(data.decode(),'WORDS = 783360, RESULT = 131072;','WORDS = 287744, RESULT = 131072;')
                text=edit(text,'put(4, WORDS * 4);','put(4, getenv("OLD_SIZE") ? 3133440 : WORDS * 4);')
                data=text.encode()
        else:
            data=(original/n).read_bytes()
            if n==DMA:h=BASE[arch][n]
        if digest(data)!=h:raise ValueError('unexpected input '+n)
        (folder/n).write_bytes(data)
    apply(folder,arch,pad)
    cpp=folder/'requester.cpp'
    s=cpp.read_text()
    if pad!=64:
        s=edit(s,'WORDS = 287744, RESULT = 131072;',f'WORDS = {g.words}, RESULT = 131072;')
        s=edit(s,'b.pad=64;',f'b.pad={pad};')
        s=edit(s,'getenv("OLD_SIZE") ? 3133440 : WORDS * 4',
               'getenv("OLD_SIZE") ? 3133440 : getenv("PREVIOUS_SIZE") ? 1150976 : WORDS * 4')
    cpp.write_text(s)
if __name__=='__main__':
    tag=sys.argv[2]
    d=Path(sys.argv[1]).resolve()
    prepare(d,tag[0],int(tag[1:].split('_')[0]))
    if tag.endswith('_sol'):
        sys.path.insert(0,str(ROOT))
        p=HERE.parent/'sol/stage.py'
        assert digest(p.read_bytes())=='62b0856e956255dabcdbf67952eaff9fcdc36db8c507d47651334b2a0bdcfff3'
        from improve.sol.stage import stage
        stage(d)
        assert digest(p.read_bytes())=='62b0856e956255dabcdbf67952eaff9fcdc36db8c507d47651334b2a0bdcfff3'

        cpp=d/'requester.cpp'
        s=edit(cpp.read_text(),'d.selected>8','d.selected>10')
        s=edit(s,'dx[]={0,-1,1,0,0,-1,1,-1,1},dy[]={0,0,0,-1,1,-1,-1,1,1};',
                    'dx[]={0,-1,1,0,0,-1,1,-1,1,-2,2},dy[]={0,0,0,-1,1,-1,-1,1,1,0,0};')
        s=edit(s,'if (!(old_reads%17)) choice=d.selected;', '''if (!(old_reads%17)) {
                choice=d.selected;
                if (choice>=9) fprintf(stderr,"LONG %u block %u\\n",unsigned(choice),unsigned(old_reads/17));
            }''')
        cpp.write_text(s)
