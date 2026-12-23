"""Generate an optional cycle-compatible motion_cache.sv from the pinned F RTL."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = '56f9772c431fadad84462cd9e0ededadb4a618b534a54be4a3742aaee6ac9daf'


def sub(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f'Expected one occurrence of {before!r}')
    return text.replace(before, after)


def render(source):
    if sha256(source).hexdigest() != BASE:
        raise ValueError('Unexpected motion cache input')
    text = source.decode()
    text = sub(text, '    wire [3:0] choice = replay ? selected : (scan && legal[candidate] ? candidate : 0);',
               '''    // Decode one vector before its first command. START launches
    // centre. Bits 0..7 then mask candidates 1..8 in command order.
    logic [7:0] following;
    logic [3:0] choice;''')
    text = sub(text, '            selected <= 0; baseline_sad <= 0;',
               '''            following <= 0; choice <= 0;
            selected <= 0; baseline_sad <= 0;''')
    text = sub(text, '                START: begin',
               '''                START: begin
                    following <= legal[8:1]; choice <= 0;''')
    text = sub(text, "                            beat <= 0; candidate <= candidate+1'b1;",
               """                            // Shift on accepted command 15 only. A stalled
                            // command keeps the address and mask unchanged.
                            following <= {1'b0,following[7:1]};
                            choice <= following[0] ? candidate + 4'd1 : 4'd0;
                            beat <= 0; candidate <= candidate+1'b1;""")
    text = sub(text, '                        selected <= winner; baseline_sad <= base_cost;',
               '''                        choice <= winner;
                        selected <= winner; baseline_sad <= base_cost;''')
    return sub(text, '            if (store && (store_addr >= 476 || store_bank >= 12))',
               '''            // Check the original combinational choice on every valid
            // command, including commands held while a response is stalled.
            if (issue && choice !== (replay ? selected : (scan && legal[candidate] ? candidate : 4'd0)))
                $fatal(1,"motion command selection diverged");
            if (store && (store_addr >= 476 || store_bank >= 12))''')


def apply(directory):
    directory = Path(directory).resolve()
    dest = directory / 'motion_cache.sv'
    if dest.is_symlink():
        raise ValueError('Use a private copy of the cache')
    root = HERE.parents[2]
    if HERE not in directory.parents and any((root / r) in directory.parents for r in 'ABCDEFGHIJK'):
        raise ValueError('Use a private working copy outside the frozen designs')
    source = dest if dest.exists() else HERE.parent / dest.name
    text = render(source.read_bytes())
    directory.mkdir(exist_ok=True, parents=True)
    temp = directory / '.timing-motion-cache.tmp'
    with temp.open('x') as f:
        f.write(text)
    temp.replace(dest)
    return dest


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('rtl_directory')
    args = parser.parse_args()
    print(apply(args.rtl_directory))
