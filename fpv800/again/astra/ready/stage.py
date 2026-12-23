"""Isolate the H output-ready cone without changing the handshake cycle."""
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DMA = 'dma_bench_wide.sv'
BEFORE = 'a6a8184f85681da32c9e525608a0208f054c29554462bb8ec2e4d846ad92694a'
AFTER = '928706e8f6f1d7dfc2ee095b4388022dbd6ee253087aac2184e1527ddbfe5fd9'

def digest(data):
    return sha256(data).hexdigest()

def replace_once(raw, old, new):
    if raw.count(old) != 1 or new in raw:
        raise ValueError('unexpected source near '+old)
    return raw.replace(old,new)

def transform(data):
    if digest(data) != BEFORE:
        raise ValueError('expected the exact H short-transfer requester')
    s=data.decode()
    s=replace_once(s,'    reg write_bar, start_command, abort_command;',
        '''    reg write_bar, start_command;
    // Two same-edge samples of the identical command. Keep the result
    // handshake local and separate from the requester and pilot enables.
    (* syn_preserve=1 *) reg abort_command;
    (* syn_preserve=1 *) reg output_abort;''')
    sample='        abort_command <= rst_n && bar_write && bar_addr == 8 && bar_write_data[1];'
    s=replace_once(s,sample,sample+'\n'+sample.replace('abort_command','output_abort'))
    s=replace_once(s,'    wire output_valid, output_ready;',
                   '    wire output_valid;\n    (* syn_keep=1 *) wire output_ready;')
    s=replace_once(s,'    assign output_ready = measuring && !output_full && !abort_command;',
                   '    assign output_ready = measuring && !output_full && !output_abort;')
    return s.encode()

def patch(data):
    result=transform(data)
    if digest(result)!=AFTER:
        raise ValueError('unexpected ready overlay digest')
    return result

def apply(rtl):
    rtl=Path(rtl).resolve()
    if not rtl.is_relative_to(ROOT/'again') or rtl.is_relative_to(ROOT/'again/cad/H/view'):
        raise ValueError('use a new private RTL copy under fpv800/again')
    src=rtl/DMA
    if src.is_symlink():
        raise ValueError('expected a regular private file')
    result=patch(src.read_bytes())
    tmp=rtl/('.'+DMA+'.ready')
    with tmp.open('xb') as f:
        f.write(result)
    tmp.replace(src)
    return AFTER

if __name__=='__main__':
    print(apply(sys.argv[1]))
