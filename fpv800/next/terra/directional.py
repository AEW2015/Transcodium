"""In-loop simulation extension. The RTL writer is unchanged. Substitute
filtered Y columns after the functional LPDDR4 read protocol, solely in the
model. Both the unfiltered write check and actual decoder LAST are verified.
"""
from pathlib import Path
from stage import HERE,one
def adapt(out,src):
    import shutil
    shutil.copy(HERE/'cdef.hpp',out)
    fast=(out/'fast.sv').read_text()
    fast=one(fast,'module fast(','''module fast(
    input wire [127:0] cdef_data,
    output wire [127:0] before_filter,
    output wire read_fire, has_skip, skip,
    output wire [10:0] sx,sy,''')
    fast=one(fast,'endmodule','''    assign before_filter=dut.memory.ref_data;
    assign read_fire=dut.memory.accept_r;
    assign has_skip=dut.lane.encoder.queued && dut.lane.encoder.syntax_ready;
    assign skip=dut.lane.encoder.syntax_skip;
    assign sx=dut.lane.encoder.syntax_x;
    assign sy=dut.lane.encoder.syntax_y;
endmodule''')
    (out/'fast.sv').write_text(fast)
    s=(out/'motion_axi.sv').read_text()
    (out/'motion_axi.sv').write_text(one(s,'.ref_data,.released,','.ref_data(fast.cdef_data),.released,'))
    src=one(src,'using namespace dram_sim;','#include "cdef.hpp"\nusing namespace dram_sim;')
    src=one(src,'Picture next;','''Picture next;
    U pos=0; vector<bool> skips;
    require(total==15232,"CDEF model requires coded 896x512");''')
    src=one(src,'        dram.drive();','''        U linear=0;
        if(!key && pos<total*2) {
            linear=2*dram.prior_word(pos/2)+(pos&1);
            put(d.cdef_data,directional::filtered.at(linear));
        }
        dram.drive();''')
    src=one(src,'        dram.pre();','''        dram.pre();
        if(d.read_fire) {
            require(!key && pos<total*2 && get<4>(d.before_filter)==directional::previous.at(linear),"CDEF prior order");
            ++pos;
        }
        if(d.has_skip) {
            require(d.sx==16*directional::unpack_x(skips.size()) && d.sy==16*directional::unpack_y(skips.size()),"CDEF skip order");
            skips.push_back(d.skip);
        }''')
    src=one(src,'    dram.finish();','''    dram.finish();
    require(pos==(key?0:total*2),"missing CDEF prior reads");
    U changed=directional::prepare(next,skips);
    ofstream filtered(string(output)+".filtered",ios::binary);
    filtered.write(reinterpret_cast<const char*>(directional::filtered.data()),next.size()*16);
    require(filtered.good(),"CDEF model save failed");''')
    src=one(src,'    fprintf(stderr," far %u",far);','''    fprintf(stderr," far %u skipped %u pixels_filtered %u",far,U(count(skips.begin(),skips.end(),true)),changed);''')
    src=one(src,'    init();','''    directional::preset=getenv("CDEF_PRESET")?atoi(getenv("CDEF_PRESET")):0;
    require(directional::preset>=0 && directional::preset<64,"bad CDEF strength");
    init();''')
    return src

def cdef_packet(packet,key,value):
    """Fixed H 480p OBU. Insert the 16-bit single-preset syntax before tx_mode."""
    from H.lpc7h import _encoder
    assert 0<=value<64
    assert packet[:2]==b'\x12\0'
    start=15 if key else 2
    header=bytearray(packet[:start+1])
    if key:
        assert header[2:4]==b'\x0a\x0b' and not(header[13]&128)
        header[13]|=128 # enable_cdef at bit 72 of sequence header payload
    assert packet[start]==0x32
    i=start+1;size=0;shift=0
    while True:
        b=packet[i];size|=(b&127)<<shift;i+=1;shift+=7
        if b<128:break
    assert len(packet)-i==size
    n=10 if key else 16
    pos=78 if key else 113
    bits=_encoder.bits(packet[i:i+n])
    assert bits[pos]=='0'
    # Damping 5, cdef_bits 0, Y primary+secondary, U/V both disabled.
    new=_encoder.pack(bits[:pos]+'1000'+f'{value:06b}'+'000000'+bits[pos:])
    assert len(new)==n+2
    return bytes(header)+_encoder.leb(size+2)+new+packet[i+n:]
