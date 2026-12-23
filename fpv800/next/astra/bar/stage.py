"""F-only BAR read timing candidate. Install only into a private RTL copy."""
import argparse
import hashlib
from pathlib import Path
import re
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = ROOT/'F/build/map/inputs'
DMA = 'dma_bench_wide.sv'
BEFORE = 'cf17449f926e9502c90f211784db1cd8b0dd48bc11acf06e79216570125e229b'
COMPLETER = 'f6d3f41759bfe014dddc0d06a0e22f42c0f71f06f29c8a58b8946008c968b33a'
AFTER = '6e6b53164c747d6d105c52f0c08e423c76b3b9a3aa0441ef5f5d3fa12ac009fa'

def digest(data):
    return hashlib.sha256(data).hexdigest()

def transform(data):
    if digest(data) != BEFORE:
        raise ValueError('Expected reviewed F unsplit DMA input')
    text = data.decode()
    start = text.index('    always @* begin\n        case (bar_addr)')
    end = text.index('\n    end\n', start) + len('\n    end')
    fields = re.findall(r'^ +([0-9]+): bar_read_data = ([^;]+);', text[start:end], re.M)
    if len(fields) != 13 or len(set(a for a, _ in fields)) != 13:
        raise ValueError('Expected 13 F read addresses')
    new = '''    // Capture the one-hot read select in FINISH_RX. dma_bar holds the
    // address through SEND. Status remains live until register_value.
    (* syn_preserve=1 *) reg [12:0] bar_match_q;
    always @(posedge clk) begin
'''
    new += ''.join(f"        bar_match_q[{i}] <= bar_addr == 10'd{a};\n"
                   for i, (a, _) in enumerate(fields))
    new += '    end\n    always @* begin\n        bar_read_data =\n'
    new += ' |\n'.join('            ({32{bar_match_q[%d]}} & %s)' % (i, value)
                      for i, (_, value) in enumerate(fields))
    new += ';\n    end'
    return (text[:start] + new + text[end:]).encode()

def candidate(data):
    result = transform(data)
    if digest(result) != AFTER:
        raise ValueError('Unexpected predecode output')
    return result

def check_completer(rtl):
    if digest((rtl/'dma_bar.sv').read_bytes()) != COMPLETER:
        raise ValueError('Expected original F completer with stable address through SEND')

def apply(rtl):
    rtl = Path(rtl).resolve()
    if any(rtl.is_relative_to(ROOT/n/'build') for n in ('F', 'H')):
        raise ValueError('Use a private copy outside original build trees')
    check_completer(rtl)
    target = rtl/DMA
    data = candidate(target.read_bytes())
    with tempfile.NamedTemporaryFile(dir=rtl, delete=False) as f:
        f.write(data)
    Path(f.name).replace(target)
    return AFTER

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rtl', type=Path)
    print(apply(parser.parse_args().rtl))
