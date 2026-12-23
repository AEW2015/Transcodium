"""Pin the H credit_spent register and output net at the original state boundary."""
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DMA = 'dma_bench_wide.sv'
BEFORE = '928706e8f6f1d7dfc2ee095b4388022dbd6ee253087aac2184e1527ddbfe5fd9'
AFTER = 'ff03c1e198e25d401b0929745439d3b63cff662de4bd79518f57024e92a21c9b'
OLD = '    reg [11:0] credit_grants, credit_spent, credit_nh_q;'
NEW = '    reg [11:0] credit_grants;\n    (* syn_preserve=1, syn_keep=1 *) reg [11:0] credit_spent;\n    reg [11:0] credit_nh_q;'

def digest(data):
    return sha256(data).hexdigest()

def replace_once(raw, old, new):
    if raw.count(old) != 1 or new in raw:
        raise ValueError('unexpected source near '+old)
    return raw.replace(old,new)

def transform(data):
    if digest(data)!=BEFORE:
        raise ValueError('expected the exact H ready requester')
    return replace_once(data.decode(),OLD,NEW).encode()

def patch(data):
    result=transform(data)
    if digest(result)!=AFTER:
        raise ValueError('unexpected credit overlay digest')
    return result

def apply(rtl):
    rtl=Path(rtl).resolve()
    if not rtl.is_relative_to(ROOT/'again') or any(rtl.is_relative_to(ROOT/'again/cad/H'/x) for x in ('view','ready')):
        raise ValueError('use a new private RTL copy under fpv800/again')
    src=rtl/DMA
    if src.is_symlink():
        raise ValueError('expected a regular private file')
    result=patch(src.read_bytes())
    tmp=rtl/('.'+DMA+'.credit')
    with tmp.open('xb') as f:
        f.write(result)
    tmp.replace(src)
    return AFTER

if __name__=='__main__':
    print(apply(sys.argv[1]))
