"""Extract the real result FIFO and serializer while excluding unused ingress."""
from stage import ROOT,HERE,NAME,BASE,CDC,render,digest
from pathlib import Path
from difflib import unified_diff
import json

variants={}
build=HERE/'build'
build.mkdir(exist_ok=True)

def wrapper(data):
    text=data.decode()
    def interval(start,end):
        return text[text.index(start):text.index(end,text.index(start))]
    return '''`timescale 1ns/1ps
module pop_test(
    input logic cam_clk,codec_clk,reset_n,clear,camera_abort,camera_begin,
    input logic desc_ready, ingress_error, result_valid,result_last,out_ready,
    input logic [63:0] result_data,
    output logic out_valid,out_last,done,fault,busy,result_ready,
    output logic [31:0] out_data,
    output logic pop, high, buffered, padding, pop_ready
);
    wire spill_error = 0;
''' + interval('    localparam logic [19:0] ENVELOPE_WORDS','    logic desc_ready,') + \
    interval('    logic tail_valid,','    stream_cdc #(.WIDTH(128)') + \
    interval('    result_cdc #(.WIDTH(65)','    always_ff @(posedge codec_clk or negedge fifo_reset_n)') + \
    interval('    (* async_reg = "true", syn_preserve = 1 *) logic error_meta, error_flag;', 'endmodule') + '''
    assign pop = tail_valid && tail_ready;
    assign pop_ready = tail_ready;
    assign high = high_word;
    assign buffered = tail_valid;
    assign padding = payload_end;
endmodule
'''

for case in 'EFGHJK':
    folder=ROOT/case/'build/map/inputs'
    src=(folder/NAME).read_bytes()
    cdc=(folder/'result_cdc.sv').read_bytes()
    kind='internal' if case in 'EFJ' else 'ddr'
    if digest(cdc)!=CDC or digest(src)!=BASE[kind]: raise ValueError(case)
    modified=render(src)
    new=wrapper(modified)
    old=wrapper(src)
    if variants and (new,old)!=ref:
        raise ValueError('Serializer or CDC differs between variants')
    ref=(new,old)
    dest=HERE/'variant'/kind
    dest.mkdir(exist_ok=True,parents=True)
    (dest/NAME).write_bytes(modified)
    (dest/'pop.patch').write_text(''.join(unified_diff(src.decode().splitlines(True),
         modified.decode().splitlines(True),'a/'+NAME,'b/'+NAME)))
    variants[case]=dict(family=kind,base=digest(src),variant=digest(modified),result_cdc=digest(cdc),
                        extracted=digest(new.encode()))
(build/'result_cdc.sv').write_bytes(cdc)
(build/'pop_test.sv').write_text(new)
(build/'baseline.sv').write_text(old)
(HERE/'variants.json').write_text(json.dumps(variants,indent=2)+'\n')
# The same C++ fixture can select the original or patched serializer. Only one
# receives clocks with reset released at any time.
inputs='cam_clk codec_clk clear camera_abort camera_begin desc_ready ingress_error result_valid result_last out_ready result_data'.split()
outputs='out_valid out_last done fault busy result_ready out_data pop high buffered padding pop_ready'.split()
module=new[:new.index('    wire spill_error')].replace('module pop_test(','module compare(\n    input logic original,')
for version,condition,body in [('old','original',old),('new','!original',new)]:
    module+='\n'
    signals=[]
    for field in outputs:
        width=' [31:0]' if field=='out_data' else ''
        module+=f'    wire{width} {version}_{field};\n'
        signals.append(f'.{field}({version}_{field})')
    conns=[f'.reset_n(reset_n && {condition})']+['.'+i for i in inputs]+signals
    module+=f'    pop_{version} {version}_dut(\n        '+',\n        '.join(conns)+'\n    );\n'
    (build/f'pop_{version}.sv').write_text(body.replace('module pop_test(',f'module pop_{version}('))
for field in outputs:
    module+=f'    assign {field} = original ? old_{field} : new_{field};\n'
(build/'compare.sv').write_text(module+'endmodule\n')
