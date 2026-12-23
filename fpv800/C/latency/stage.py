"""Offline only. Build an isolated simulation variant from the routed C inputs."""
from pathlib import Path
from hashlib import sha256
import json

HERE=Path(__file__).resolve().parent
SOURCE=HERE.parent/'build/staged/rtl'
BASE=HERE.parent/'verify'
BUILD=HERE/'build'
RTL=BUILD/'rtl'


def replace(text,old,new):
    if text.count(old)!=1:
        raise ValueError(f'expected one match for {old!r}')
    return text.replace(old,new)


def ingress(data):
    data=replace(data,'    logic [7:0] word_index;', (HERE/'declarations.svh').read_text())
    data=replace(data,'(state == INPUT_FRAME && pixel_ready)', '(state == INPUT_FRAME && (!is_sample || pixel_ready))')
    data=replace(data,'.pixel_valid(state==INPUT_FRAME && host_valid)', '.pixel_valid(state==INPUT_FRAME && host_valid && is_sample)')
    data=replace(data,'if (word_index == 95) begin','''if (!is_sample && host_data != 32'h80808080) bad <= 1;
                    if (word_index == end_of_record) begin''')
    data=replace(data,'            default: ;\n        endcase\n    end\n    always_ff',
                       '            default: ;\n        endcase\n'+(HERE/'prefix.svh').read_text()+'    end\n    always_ff')
    data=replace(data,'                SEND: if (out_ready)', '                SEND: if (out_ready && frame_ok && !prefix_active)')
    data=replace(data,'endmodule',(HERE/'certify.svh').read_text()+'endmodule')
    return data


def probe(data):
    data=replace(data,'    output wire         rd_valid,', '''    output wire         first_ok, frame_ok, prefix_active, ready, valid, packet_end,
    output wire         in_wait, in_fire, in_last, sink_fire, sink_last, ring_wait, lane_fault,
    output wire [63:0]  qdata,
    output wire         rd_valid,''')
    return replace(data,'endmodule','''    assign first_ok=dut.encode.encoders.first_ok;
    assign frame_ok=dut.encode.encoders.frame_ok;
    assign prefix_active=dut.encode.encoders.prefix_active;
    assign ready=dut.encode.encoders.out_ready;
    assign valid=dut.encode.encoders.out_valid;
    assign packet_end=dut.encode.encoders.out_last;
    assign qdata=dut.encode.encoders.out_data;
    assign lane_fault=dut.encode.encoders.error;
    assign in_wait=dut.input_valid && !dut.input_ready;
    assign in_fire=dut.input_take;
    assign in_last=dut.input_last;
    assign sink_fire=dut.encode.encoders.accept;
    assign sink_last=dut.encode.encoders.host_last;
    assign ring_wait=dut.encode.encoders.host_valid && !dut.encode.encoders.host_ready;
endmodule''')


def cpp(data):
    # The error flag resets the lane and cancels any stalled read.
    data=replace(data,'if (held && (!d.rd_valid','if (!d.lane_fault && held && (!d.rd_valid')
    data=replace(data,'    bool reading=', '''    unsigned in_stalls=0, in_count=0, sink_count=0, ring_stalls=0;
    unsigned first_offer=0,first_input=0,end_input=0,first_output=0,end_sink=0,first_payload=0;
    unsigned prefix_beats=0, pad=0, prefix=0, origin=0;
    bool reading=''')
    data=replace(data,'        if (!watching) return;', '''        if (!watching) return;
        if (d.ring_wait) ++ring_stalls;
        if (d.first_ok && sink_count < 96+pad) fail("early first-record approval");
        if (d.frame_ok && sink_count != WORDS) fail("early payload approval");
        if (d.sink_fire) {
            ++sink_count;
            if (d.sink_last) end_sink=ticks-origin;
        }
        if (d.valid) {
            if (d.lane_fault) fail("offered output after fault");
            if (!first_offer) first_offer=ticks-origin;
            if (!d.first_ok) fail("unvalidated result");
            if (d.prefix_active) {
                if (d.qdata || d.packet_end) fail("nonzero prefix");
                if (d.ready) ++prefix_beats;
            } else {
                if (prefix_beats!=prefix || !d.frame_ok || !end_sink) fail("early payload");
                if (!first_payload) first_payload=ticks-origin;
            }
        }''')
    data=replace(data,'        accepted = d.rx_valid', '''        if (watching) {
            if (d.in_wait) ++in_stalls;
            if (d.in_fire) {
                if (!first_input) first_input=ticks-origin;
                ++in_count;
                if (d.in_last) end_input=ticks-origin;
            }
        }
        accepted = d.rx_valid''')
    data=replace(data,'                    if (!writes) first = v;', '''                    if (!writes) { first = v; first_output=ticks-origin; }''')
    data=replace(data,'if (d.bar_addr == 1 && (d.bar_read_data & 0xf0)) fail("status error");','''if (d.bar_addr == 1 && (d.bar_read_data & 0xf0)) {
            if (got_fence || fence || first_payload || writes>2*prefix) fail("payload escaped rejected frame");
            for (auto x:result) if (x) fail("nonzero result on failure");
            fail("status error");
        }''')
    data=replace(data,'        watching=true;', '''        origin=base;
        first_offer=first_input=end_input=first_output=end_sink=first_payload=0;
        in_stalls=in_count=sink_count=ring_stalls=prefix_beats=0;
        watching=true;''')
    data=replace(data,'        previous=current;', '''        if (in_count!=WORDS || sink_count!=WORDS || !first_input || !end_input ||
                !end_sink || !first_payload || prefix_beats!=prefix) fail("monitor count");
        previous=current;''')
    data=replace(data,'rd_holds %u\\n",','rd_holds %u in_stalls %u ring_stalls %u first_input %u end_input %u end_sink %u first_offer %u first_payload %u first_output %u prefix_beats %u\\n",')
    data=replace(data,'unsigned(current.size()),read_holds);','''unsigned(current.size()),read_holds,in_stalls,ring_stalls,
            first_input,end_input,end_sink,first_offer,first_payload,first_output,prefix_beats);''')
    data=replace(data,'    if (argc < 5 || argc%4 != 1) {','''    if (argc < 7) return 2;
    Verilated::commandArgs(argc,argv);
    unsigned pad=0,prefix=0;
    if (sscanf(argv[argc-2],"+pad=%u",&pad)!=1 ||
        sscanf(argv[argc-1],"+prefix=%u",&prefix)!=1) return 2;
    argc-=2;
    if (argc < 5 || argc%4 != 1) {''')
    return replace(data,'    Bench b(argv[1]);','''    Bench b(argv[1]);
    b.pad=pad;
    b.prefix=prefix;''')


if __name__=="__main__":
    RTL.mkdir(parents=True,exist_ok=True)
    metadata={}
    for line in (BASE/"build/sources.sha256").read_text().splitlines():
        digest,name=line.split()
        data=(SOURCE/name).read_bytes()
        assert digest==sha256(data).hexdigest()
        if name=='ingress_pair.sv':
            data=ingress(data.decode()).encode()
        metadata[name]=sha256(data).hexdigest()
        (RTL/name).write_bytes(data)
    for name,fn in [('probe.sv',probe),('requester.cpp',cpp)]:
        text=fn((BASE/name).read_text())
        metadata[name]=sha256(text.encode()).hexdigest()
        (RTL/name).write_text(text)
    (BUILD/'staged.json').write_text(json.dumps(metadata,indent=2)+'\n')
