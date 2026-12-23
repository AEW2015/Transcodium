"""One-file DMA timing candidate for the split-reset AXI/APB builds."""
from pathlib import Path
from hashlib import sha256
from argparse import ArgumentParser
import re
import shutil

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
BASE='a7a796b8494de654419a0200b38308f6115cb620befec3e9bd11ca7864a9528d'
CDC='a57d571601b8a0d67bc357f30fac71d77df19881e3f61bd06489ff1964e64011'
DMA='dma_bench_wide.sv'

def digest(data):
    return sha256(data).hexdigest()

def patch(path):
    data=Path(path).read_bytes()
    if digest(data)!=BASE: raise ValueError('Expected split-reset APB DMA baseline')
    text=data.decode()
    old='    stream_cdc #(.WIDTH(256),.ADDRESS_BITS(2)) ddr_stats ('
    if text.count(old)!=1: raise ValueError('Missing stats crossing')
    text=text.replace(old,'''    // A distributed 4x256 FIFO gives the 250 MHz sink a registered
    // output instead of the unregistered EBR data-to-Q path.
    result_cdc #(.WIDTH(256),.ADDRESS_BITS(2)) ddr_stats (''')
    start=text.index('    always @* begin\n        case (bar_addr)')
    end=text.index('\n    end\n',start)+len('\n    end')
    fields=re.findall(r'^\s+(\d+): bar_read_data = ([^;]+);',text[start:end],re.M)
    if len(fields)!=21: raise ValueError('Unexpected BAR fields')
    # Do not pipeline mutable status data. The original completer holds
    # bar_addr from ADDRESS until the final beat of SEND, well beyond the
    # read decode edge. Write addresses remain combinational.
    new='''    // Predecode the read address while dma_bar resolves the requester.
    // Status is sampled live by the original register_value register.
    (* syn_preserve=1 *) reg [20:0] bar_match_q;
    always @(posedge clk) begin
'''
    new+=''.join(f"        bar_match_q[{j}] <= bar_addr == 10'd{a};\n" for j,(a,_) in enumerate(fields))
    new+='    end\n    always @* begin\n        bar_read_data =\n'
    new+=' |\n'.join('            ({32{bar_match_q[%d]}} & %s)'%(j,value) for j,(_,value) in enumerate(fields))
    new+=';\n    end'
    return text[:start]+new+text[end:]

def apply(rtl):
    rtl=Path(rtl).resolve()
    if any((ROOT/n/'build'/v/'rtl').resolve()==rtl for n in 'HK' for v in ('apb','release','staged')):
        raise ValueError('Use a private copy of the RTL')
    if digest((rtl/'result_cdc.sv').read_bytes())!=CDC: raise ValueError('Unexpected result FIFO')
    data=patch(rtl/DMA)
    tmp=rtl/'.dma.new'
    with tmp.open('x') as f: f.write(data)
    tmp.replace(rtl/DMA)
    return digest(data.encode())

def prepare(case):
    target=HERE/'build'/case/'rtl'
    shutil.copytree(ROOT/case/'build/apb/rtl',target)
    print(case,target,apply(target))

if __name__=='__main__':
    p=ArgumentParser(description=__doc__)
    p.add_argument('rtl',nargs='?')
    p.add_argument('--prepare',action='store_true')
    args=p.parse_args()
    if args.prepare:
        for case in 'HK': prepare(case)
    elif args.rtl:
        print(apply(args.rtl))
    else: p.error('Specify private RTL directory or --prepare')
