"""Compare new LPDDR adapter completions to the independent AXI simulation."""
from argparse import ArgumentParser
from contextlib import ExitStack
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from record import CODECS, Recorder, TICKS, require
from drone_profiles import profile_id
from cam8 import RAW_BYTES, PairingError, Parser
from av2_benchmark import packets


def check(test, baseline, reference=None):
    sizes = [list(map(int, line.split())) for line in (test/'sizes.txt').read_text().splitlines()]
    capture = json.loads((baseline/'capture.json').read_text())
    require(3 <= len(sizes) <= capture['count'], 'Need at least three frames and a matching baseline')
    with ExitStack() as stack:
        writer = Recorder(test, len(sizes), stack, profile_id(capture['variant']))
        src = stack.enter_context((reference or baseline/'reference.i420').open('rb'))
        output = stack.enter_context((test/'sample.bin').open('rb'))
        for index, (num, size, issue, elapsed) in enumerate(sizes):
            data = output.read(size)
            require(index == num and len(data) == size and elapsed < TICKS//30, 'Bad timing record')
            if not index:
                try:
                    Parser().parse(data, 0)
                except PairingError:
                    pass
                else:
                    raise AssertionError('Camera parser did not reject yuy8')
            writer(index, src.read(RAW_BYTES), data, 0)
            require(writer.ticks[-1] == issue, 'Timestamp mismatch')
        require(not output.read(1), 'Extra completion')
    for codec in CODECS:
        actual = list(packets(test/f'{codec}.ivf', codec, len(sizes)))
        expected = list(packets(baseline/f'{codec}.ivf', codec, capture['count']))
        require(actual == expected[:len(actual)], f'{codec} payload changed')
        print(codec, 'keys', [int(r['key']) for r in writer.rows[codec]])
    print('YUY8_PIXELS_AND_PACKETS_PASS', len(sizes))


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('test', type=Path)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('--reference', type=Path, help='Padded I420 for the same window')
    args = parser.parse_args()
    check(args.test, args.baseline, args.reference)
