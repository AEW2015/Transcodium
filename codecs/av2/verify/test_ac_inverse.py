"""Cross-check Q80 intra prediction and all 256 inverse pixels with stock AVM."""
from argparse import ArgumentParser
from ast import literal_eval
from hashlib import sha256
from pathlib import Path
from random import Random
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / 'tools/build'
sys.path.insert(0, str(ROOT/'model'))
from ac_inverse import KERNEL, predict, inverse

ZERO = (0,)*35


def vectors():
    # Exercise all possible edge sums, both ties and the missing-edge rules.
    for top in range(4081):
        yield top, None, 0, ZERO
        yield None, top, 0, ZERO
    for total in range(8161):
        yield total//2, (total+1)//2, 0, ZERO
    for dc in range(-666, 667):
        yield None, None, dc, ZERO
    for k in range(35):
        for level in range(-127,128):
            yield None, None, 0, ZERO[:k]+(level,)+ZERO[k+1:]
    # Drive intermediate saturation, final clipping and nonconstant edge sums.
    for dc in (-666,-1,0,1,666):
        for a in (-127,127):
            for t in (0,2048,4080):
                yield t, t, dc, (a,)*35
    rng = Random(477)
    for _ in range(2048):
        yield (rng.randrange(4081), rng.randrange(4081), rng.randrange(-666,667),
               tuple(rng.randrange(-127,128) for _ in range(35)))


def run(work, avm, rtl):
    c_inputs = work/'blocks.txt'
    tb_inputs = work/'edges.hex'
    expected = bytearray()
    with c_inputs.open('w') as c, tb_inputs.open('w') as sv:
        for i, (top,left,dc,ac) in enumerate(vectors()):
            p = predict(top,left)
            block = inverse(p,dc,ac)
            expected.append(p)
            expected.extend(block)
            print(-1 if top is None else top, -1 if left is None else left, dc, *ac, file=c)
            packed = bytes(v & 255 for v in reversed(ac)).hex()
            print(f'{p:02x} {dc & 2047:03x} {packed} {sum(block[-16:]):03x} '
                  f'{sum(block[15::16]):03x}',file=sv)
    count = i+1
    print(f'AV2_AC_MODEL blocks={count} sha256={sha256(expected).hexdigest()}', flush=True)
    if avm:
        table = (BUILD/'dct_kernel16.h').read_text().split('=',1)[1].strip().rstrip(';')
        assert KERNEL == literal_eval(table.replace('{','(').replace('}',')'))
        oracle = work/'avm_inverse'
        subprocess.run(['cc','-O2','-DNDEBUG','-std=c11',f'-I{BUILD}/avm',f'-I{BUILD}/bin',
                        f'-I{BUILD}/avm/third_party/tensorflow',ROOT/'tools/check_ac_inverse.c',
                        BUILD/'bin/libavm.a','-lm','-o',oracle],check=True)
        with c_inputs.open('rb') as src:
            got = subprocess.check_output([oracle],stdin=src)
        if got != expected:
            i = next((i for i,(a,b) in enumerate(zip(got,expected)) if a!=b),
                     min(len(got),len(expected)))
            raise ValueError(f'block {i//257} offset {i%257} (0=prediction) '
                             f'AVM {got[i:i+1]} expected {expected[i:i+1]}')
        print(f'AV2_AC_AVM_PASS pixels={count*256}',flush=True)
    if rtl:
        dut = ROOT/'rtl/av2_ac_inverse.sv'
        subprocess.run(['verilator','--lint-only','--Wall',dut],check=True)
        subprocess.run(['verilator','--binary','--timing','-j','4','--top-module','av2_ac_inverse_tb',
                        '--Mdir',work/'obj',dut,ROOT/'verify/av2_ac_inverse_tb.sv'],check=True)
        report = subprocess.check_output([work/'obj/Vav2_ac_inverse_tb',f'+vectors={tb_inputs}'],
                                         text=True)
        print(report)
        assert f'AV2_AC_RTL_PASS blocks={count} cycles=143' in report


if __name__ == '__main__':
    ap = ArgumentParser(description=__doc__)
    ap.add_argument('--avm',action='store_true',help='Build and run the libavm.a oracle')
    ap.add_argument('--rtl',action='store_true',help='Build and run the Verilator testbench')
    args = ap.parse_args()
    with TemporaryDirectory(prefix='av2-ac-inverse-') as d:
        run(Path(d),args.avm,args.rtl)
