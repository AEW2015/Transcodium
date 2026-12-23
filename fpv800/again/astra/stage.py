"""Short LPC7 transport for private F and H MIX RTL copies. Apply before any codec edits."""
import argparse
import difflib
import json
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MIX = ROOT / 'next/cad'
PACKETS = 8992
H2C = PACKETS * 128
WORDS = H2C // 4
C2H = 524288
DMA = 'dma_bench_wide.sv'
INGRESS = 'ingress_pair.sv'
ENC = 'lpc7_encode.sv'
BASE = {
    'F': {
        DMA:'cf17449f926e9502c90f211784db1cd8b0dd48bc11acf06e79216570125e229b',
        INGRESS:'bbb42fdc344b45d64b4d64f28f194486b0d6fb23f910345a3780a8c201f982be',
        ENC:'7928a3105a197bc4c636ca2b26399f8a2e600786b0a15e43767b23853b0ee29e',
    },
    'H': {
        DMA:'084ebf610f0fa24210d7cada876a2ab5f125fc37070b5757dfa7c3c548a0282b',
        INGRESS:'4fbeaab98ee7401afa6126e6695acccaef581218e0299d901893254e4f472123',
        ENC:'10cfbd300caa8856bdffdfe9d4caa3496dd9b177cb1915d1c0cdf0d413ad12bd',
    },
}
AFTER = {
    "F": {
        "dma_bench_wide.sv": "c74b61574b0df17a4834db67d3d53204f20df76e68f590be551426ab6659db5e",
        "ingress_pair.sv": "178af9119c61da2d86a8b60576f6a7b3f89bd0fb0cb0199d71f743a98e651092"
    },
    "H": {
        "dma_bench_wide.sv": "a6a8184f85681da32c9e525608a0208f054c29554462bb8ec2e4d846ad92694a",
        "ingress_pair.sv": "0ff86b649ef3c5a082fda27a1decdbb181046caf19c86752529b568e0f619e9d"
    }
}
if H2C != 1792*(384+256)+4096 or H2C != 1150976 or WORDS != 287744:
    raise ValueError('unexpected LPC7 layout')

def digest(data):
    return sha256(data).hexdigest()

def edit(text, old, new):
    if text.count(old)!=1 or text.count(new)!=0:
        raise ValueError(f'Expected exactly one {old!r} and no {new!r}')
    return text.replace(old, new)

def revised(arch, name, data):
    if digest(data) != BASE[arch][name]:
        raise ValueError(f'{arch} {name} differs from frozen mix source')
    s=data.decode()
    if name==DMA:
        s=edit(s, "duration == 32'd3133440", f"duration == 32'd{H2C}")
        s=edit(s, "PACKETS = 15'd24480;", f"PACKETS = 15'd{PACKETS};")
        s=edit(s, "24,480 non-crossing requests", "8,992 non-crossing requests")
    elif name==INGRESS:
        s=edit(s, "total == 20'd783359", f"total == 20'd{WORDS-1}")
        op='==' if arch=='F' else '!='
        s=edit(s, f"total {op} 783360", f"total {op} {WORDS}")
    return s.encode()

def validate(rtl, arch):
    data={}
    for name in BASE[arch]:
        d=revised(arch,name,(rtl/name).read_bytes())
        if digest(d) != AFTER[arch].get(name,BASE[arch][name]):
            raise ValueError(f'{arch} {name} unexpected replacement')
        if name in AFTER[arch]:
            data[name]=d
    return data

def apply(rtl, arch):
    rtl=Path(rtl).resolve()
    if arch not in BASE or any(rtl.is_relative_to(parent) for parent in
            (ROOT/'next', ROOT/'F', ROOT/'H')):
        raise ValueError('Expected a private copy of F or H mix/rtl')
    names=validate(rtl,arch)
    for name, data in names.items():
        tmp=rtl/('.'+name+'.short')
        with tmp.open('xb') as f:
            f.write(data)
        tmp.replace(rtl/name)
    return dict(AFTER[arch])

def report():
    data={}
    for arch in BASE:
        original=MIX/arch/'mix/rtl'
        delta=''
        for name, new in validate(original,arch).items():
            delta+=''.join(difflib.unified_diff((original/name).read_text().splitlines(True),
                new.decode().splitlines(True),fromfile='a/'+name,tofile='b/'+name))
        (HERE/f'{arch}.patch').write_text(delta)
        data[arch]=dict(original=BASE[arch],updated=AFTER[arch],
            normalized_dma_sha256=digest(validate(original,arch)[DMA].replace(
                b'!write_large && !pilot_meta && !split;',b'!write_large;')))
    (HERE/'transport.json').write_text(json.dumps(dict(input_bytes=H2C, input_words=WORDS,
        packets=PACKETS, output_bytes=C2H, sources=data), indent=2)+'\n')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('arch',choices=['F','H','report'])
    parser.add_argument('rtl',nargs='?')
    opt=parser.parse_args()
    if opt.arch=='report':
        report()
    elif not opt.rtl:
        parser.error('Provide private RTL directory')
    else:
        print(json.dumps(apply(opt.rtl,opt.arch),indent=2))
