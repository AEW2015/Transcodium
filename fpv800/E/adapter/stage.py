"""Stage G from E's skip codec with LAST in FPGA-attached LPDDR4."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil

HERE=Path(__file__).resolve().parent
E=HERE.parent
BASE=E/'build/staged/rtl'
EXPECTED={
    'ingress_pair.sv':'b2cf2e518c95217b1b4c4a9202c660259c72a87f183812243b08a4cce303dafa',
    'lpc7_encode.sv':'7928a3105a197bc4c636ca2b26399f8a2e600786b0a15e43767b23853b0ee29e',
    'dma_bench_wide.sv':'cf17449f926e9502c90f211784db1cd8b0dd48bc11acf06e79216570125e229b',
    'stream_cdc.sv':'376334dc9230e0f061992e6823bf7c2aa90a832f5115b528798214586d5a4e70',
    'rtl.f':'c113d2c2da2373571db9dafe951eed7b7898dc7ee717c8e313077b304f1fad30',
}
def digest(p):
    return sha256(p.read_bytes()).hexdigest()

def sub(s,a,b):
    if s.count(a)!=1:
        raise ValueError(f'Expected one {a!r}')
    return s.replace(a,b)

def ports(backend):
    start=backend.index('    output logic [3:0] axi_awid')
    axi=backend[start:backend.index('\n);',start)].replace('logic','wire')
    names=re.findall(r'\baxi_[a-z]+\b',axi)
    if len(names)!=len(set(names)) or not {'axi_awvalid','axi_bready','axi_rlast'}<=set(names):
        raise ValueError('Unexpected master interface')
    return ('    input wire axi_clk, ddr_reset_n, ddr_trained,\n    output wire ddr_fault,\n'+axi+',\n',
            ','.join('.'+n for n in names))

def ingress(s,axi_connections):
    s=sub(s,'// LPC7 host playback only.', '// FPGA-attached LPDDR4 stores the previous reconstruction.')
    s=sub(s,'Partial in-place writes invalidate the reference until success.',
          'The new generation becomes visible after complete readback and a commit acknowledgment.')
    s=sub(s,'CHECK_HI,FOOT_ID,FOOT_INFO}', 'CHECK_HI,FOOT_ID,FOOT_INFO,WAIT_RAM,VALIDATE,WAIT_ACK}')
    s=sub(s,'    wire run = !reset && !fault && !bad;', '''    wire store_ready;
    (* async_reg="true", syn_preserve=1 *) logic [1:0] port_release;
    always_ff @(posedge clk or negedge ddr_reset_n)
        if (!ddr_reset_n) port_release <= 0;
        else port_release <= {port_release[0],1'b1};
    wire run = !reset && !fault && !bad && !ddr_fault && port_release[1];''')
    s=sub(s,'assign error = bad || fault;', 'assign error = bad || fault || ddr_fault;')
    s=sub(s,'assign frame_ready = run && state == IDLE;', 'assign frame_ready = run && state == IDLE && store_ready;')
    a=s.index('    last_ram memory (')
    b=s.index('    // Observation only.',a)
    body=sub((HERE/'memory.svh').read_text(),'// AXI_CONNECTIONS',axi_connections)
    s=s[:a]+body+s[b:]
    s=sub(s,'    // Observation only. Every accepted replacement including its zero padding',
          '    // The outgoing write check also guards use of the previous generation. Every replacement')
    s=sub(s,'            bad <= fault && !reset;', '''            bad <= fault && !reset;
            last_check <= 0;
            checks_ok <= 0;''')
    s=sub(s,'        end else if (!bad) begin', '''        end else if (ddr_fault || (!port_release[1] && (state != IDLE || have_last))) begin
            bad <= 1; coding <= 0; have_last <= 0;
        end else if (!bad) begin''')
    s=sub(s,'''                        if (!drained || state != DRAIN) bad <= 1;
                        state <= FETCH; ptr <= 0; word_out <= 0; coding <= 0;''','''                        if (state != DRAIN || !first_ok || !complete || total != 783360)
                            bad <= 1;
                        state <= WAIT_RAM; ptr <= 0; word_out <= 0; coding <= 0;''')
    s=sub(s,'                FETCH: state <= SHIFT_BYTE;', '''                // Entropy may finish before the last AXI write response.
                // Preserve the tile while readback and the prior-stream check finish.
                WAIT_RAM: if (drained) begin
                    checks_ok <= write_check == check_q && (key || read_check == last_check);
                    state <= VALIDATE;
                end
                VALIDATE: begin
                    if (!checks_ok) bad <= 1;
                    else if (publish && commit_ready) state <= WAIT_ACK;
                end
                WAIT_ACK: if (commit_done) begin
                    last_check <= check_q;
                    state <= FETCH;
                end
                FETCH: state <= SHIFT_BYTE;''')
    s=sub(s,'''            if (state == DRAIN && run && first_ok && !lane_reset && drained &&
                complete && !invalid && byte_valid && byte_last &&
                !byte_abort && len < 8192 && total == 783360)
                frame_ok <= 1;''','''            if (state == WAIT_ACK && commit_done && run)
                frame_ok <= 1;''')
    return s

def apply(rtl):
    rtl=Path(rtl).resolve()
    for name,h in EXPECTED.items():
        if digest(rtl/name)!=h:
            raise ValueError(f'Different E source {name}')
    backend=(E/'ddr/last_axi.sv').read_text()
    io,axi=ports(backend)
    inner=io+'    output wire [255:0] ddr_snapshot,\n'
    conn='        .axi_clk,.ddr_reset_n,.ddr_trained,.ddr_fault,.ddr_snapshot,\n        '+axi+',\n'
    lane=sub((rtl/'ingress_pair.sv').read_text(),'    input  logic clk, reset, fault,',inner+'    input  logic clk, reset, fault,')
    encode=sub((rtl/'lpc7_encode.sv').read_text(),'module lpc7_encode (\n','module lpc7_encode (\n'+inner)
    encode=sub(encode,' encoders (\n',' encoders (\n'+conn)
    dma=sub((rtl/'dma_bench_wide.sv').read_text(),'module dma_bench_wide (\n','module dma_bench_wide (\n'+io)
    dma=sub(dma,'    lpc7_encode encode (\n',(HERE/'status.svh').read_text()+'    lpc7_encode encode (\n'+conn)
    bars=''.join(f'            {32+j}: bar_read_data = ddr_latched[{32*j}+:32];\n' for j in range(8))
    dma=sub(dma,'            default: bar_read_data = 0;',bars+'            default: bar_read_data = 0;')
    fl=sub((rtl/'rtl.f').read_text(),'last_ram.sv\n','last_axi.sv\n')
    files={'last_axi.sv':backend,'ingress_pair.sv':ingress(lane,axi),
           'lpc7_encode.sv':encode,'dma_bench_wide.sv':dma,'rtl.f':fl}
    for name,s in files.items():
        (rtl/name).write_text(s)
    return {f:digest(rtl/f) for f in files}

def stage(rtl,copy=False):
    rtl=Path(rtl).resolve()
    if any((E.parent/p).resolve() in rtl.parents for p in 'ABCD') or (E/'build').resolve() in rtl.parents:
        raise ValueError('Use a private staging directory')
    if copy:
        shutil.copytree(BASE,rtl,dirs_exist_ok=True)
    return apply(rtl)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('rtl_directory',nargs='?',default=HERE/'build/rtl')
    p.add_argument('--copy',action='store_true',help='Copy the current E baseline first')
    args=p.parse_args()
    print(json.dumps(stage(args.rtl_directory,args.copy),indent=2))
