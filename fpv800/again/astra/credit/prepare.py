"""Check all H/ready P6 simulation hashes before staging the credit candidate."""
import sys
from pathlib import Path
from stage import HERE,ROOT,DMA,BEFORE,AFTER,apply,digest,replace_once

def prepare(d):
    if d.parent!=HERE or not d.name.startswith('sim.'):
        raise ValueError('private working directory required')
    reference=HERE.parent/'H_p6/inputs.sha256'
    if digest(reference.read_bytes())!='f14036494634ed8dc145d0dcc6720d25158142fa844c47d430930735f87e6fd8':
        raise ValueError('H P6 simulation inputs changed')
    rtl=ROOT/'again/cad/H/ready/rtl'
    tb=ROOT/'H/build/sim-dma/verify'
    for line in reference.read_text().splitlines():
        h,n=line.split()
        if n=='rtl.f':
            data=('\n'.join(x for x in (rtl/n).read_text().splitlines() if x not in ('lpddr4_mc.sv','lpddr4_apb_init_debug.sv'))+'\n').encode()
        elif n=='pilot_scaler.sv':
            data=(ROOT/'F/build/staged/rtl'/n).read_bytes()
        elif n=='requester.cpp':
            text=replace_once((tb/n).read_text(),'WORDS = 783360, RESULT = 131072;', 'WORDS = 287744, RESULT = 131072;')
            data=replace_once(text,'put(4, WORDS * 4);', 'put(4, getenv("OLD_SIZE") ? 3133440 : WORDS * 4);').encode()
        elif n in ('probe.sv','port.hpp'):
            data=(tb/n).read_bytes()
        else:
            data=(rtl/n).read_bytes()
        if n==DMA:
            assert digest(data)==BEFORE
        elif digest(data)!=h:
            raise ValueError('H P6 source mismatch '+n)
        (d/n).write_bytes(data)
    # Testbench-only observations against the unmodified ready predicate.
    p=d/'probe.sv'
    p.write_text(replace_once(p.read_text(),'endmodule','''    always @(posedge clk) if (rst_n) begin
        if (dut.abort_command !== dut.output_abort)
            $fatal(1, "ready replica mismatch");
        if (dut.output_ready !== (dut.measuring && !dut.output_full && !dut.abort_command))
            $fatal(1, "ready changed cycle");
        if (dut.abort_command && dut.measuring && !dut.output_full)
            $display("ABORT_SUPPRESSED_READY");
    end
endmodule'''))
    p=d/'requester.cpp'
    p.write_text(replace_once(p.read_text(), '        while (reads < 16 * 32) step();','''        while (reads < 16 * 32) step();
        if (getenv("PULSE_ABORT")) {
            put(8,2);
            for (int i=0; i<4; i++) step();
            fprintf(stderr,"ABORT sample at %u DMA words issued, %u returned, %u written\\n",
                    reads,returned,writes);
            fflush(stdout);
            exit(42);
        }'''))

    frozen=HERE.parent/'ready/H_p6/inputs.sha256'
    assert digest(frozen.read_bytes())=='9e44c7d476d46ae521acb9a252e0618a2e66efccd136db6786254aa9f10653e6'
    current=''.join(digest(p.read_bytes())+'  '+p.name+'\n' for p in sorted(d.iterdir()))
    assert current==frozen.read_text()
    apply(d)
    assert (d/DMA).read_bytes().replace(b'    reg [11:0] credit_grants;\n    (* syn_preserve=1, syn_keep=1 *) reg [11:0] credit_spent;\n    reg [11:0] credit_nh_q;',b'    reg [11:0] credit_grants, credit_spent, credit_nh_q;')==(rtl/DMA).read_bytes()

if __name__=='__main__':
    prepare(Path(sys.argv[1]).resolve())
