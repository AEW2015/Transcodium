#!/usr/bin/env python3
"""Generate independent H.264 CABAC arithmetic and flow-control test vectors."""

import argparse
from collections import Counter
from hashlib import sha256
from itertools import repeat
import json
from pathlib import Path
from random import Random
import subprocess
from tempfile import TemporaryDirectory
from zlib import crc32


HERE = Path(__file__).resolve().parent
DECISION, BYPASS, TERMINATE, RESERVED = range(4)
# OpenH264 tuples serialized as {defined, m, n}, model-major, with zero for an undefined address.
COEFFICIENT_TUPLES_SHA256 = 'eed544091864ed8f57772df7f5ae03cdeba9b93024b94391b356ca38f8b60088'
# Independently transposed from OpenH264 Table 9-44 and paired Table 9-45 data.
RANGE_COLUMNS = bytes.fromhex("""
    8080807b746f69645f5a55514d4945423e3b383533302e2b2927252321201e1d
    1b1a1817161514131211100f0e0e0d0c0c0b0b0a0a0909080807070706060602
    b0a79e968e87807a746e68635e5955504c4845413e3b383532302d2b29272523
    211f1e1c1b1a1817161514131211100f0e0e0d0c0c0b0b0a0909090808070702
    d0c5bbb2a9a0989089827b756f69645f5a56514d4945423f3b383633302e2b29
    27252321201e1d1b1a1917161514131211100f0f0e0d0c0c0b0b0a0a09090802
    f0e3d8cdc3b9afa69e968e87807a746e68635e5955504c4845413e3b38353230
    2d2b29272523211f1e1c1b191817161514131211100f0e0e0d0c0c0b0b0a0902
""")
TRANSITIONS = bytes.fromhex("""
    000100020103020402050406040705080609070a080b090c090d0b0e0b0f0c10
    0d110d120f130f1410151016121712181319131a151b151c161d161e171f1820
    182119221a231a241b251b261c271d281d291e2a1e2b1e2c1f2d202e202f2130
    213121322233223423352336233724382439243a253b253c253d263e263e3f3f
""")


class Trace:
    def __init__(self):
        self.events = []
        self.bits = []
        self.range = 0
        self.offset = 0
        self.active = False
        self.cases = Counter()

    def reset(self):
        self.events.append(('R', len(self.bits)))
        self.active = False

    def start(self, offset):
        self.bits.extend(f'{offset:09b}')
        self.range, self.offset = 510, offset
        self.active = offset < self.range
        self.events.append(('S', int(not self.active), self.range, self.offset, len(self.bits)))

    def read_bit(self, bits):
        value = next(bits)
        self.bits.append(str(value))
        return value

    def bin(self, mode, state=0, mps=0, bits=None):
        if not self.active:
            raise ValueError('oracle received a command before arithmetic initialization')
        if bits is None:
            bits = repeat(0)
        size_before = len(self.bits)
        symbol, next_state, next_mps = 0, 0, 0
        if mode == DECISION:
            column = self.range // 64 - 4
            lps_count = RANGE_COLUMNS[64 * column + state]
            mps_count = self.range - lps_count
            is_mps = self.offset < mps_count
            if is_mps:
                self.range = mps_count
            else:
                self.offset -= mps_count
                self.range = lps_count
            symbol = mps if is_mps else 1 - mps
            next_state = TRANSITIONS[2 * state + is_mps]
            next_mps = mps if state != 0 or is_mps else 1 - mps
            self.cases['decision', column, state, mps, is_mps] += 1
        elif mode == BYPASS:
            symbol, self.offset = divmod(2 * self.offset + self.read_bit(bits), self.range)
        elif mode == TERMINATE:
            self.range -= 2
            symbol = int(self.offset >= self.range)
            self.active = not symbol

        if self.active:
            while self.range < 256:
                self.range *= 2
                self.offset = 2 * self.offset + self.read_bit(bits)
            if self.offset >= self.range:
                raise ValueError('oracle produced an invalid arithmetic interval')
        self.cases['mode', mode, symbol, len(self.bits) - size_before] += 1
        self.events.append(('C', mode, state, mps, symbol, int(mode == DECISION), next_state,
                            next_mps, int(mode == RESERVED), self.range, self.offset, len(self.bits)))
        return symbol, next_state, next_mps

    def write(self, path):
        with path.open('w') as output:
            print(''.join(self.bits) + '10101010', file=output)
            for event in self.events:
                print(*event, file=output)


def directed(trace):
    # The primer picks the requested range class while preserving the exact initial offset.
    for column, primer in enumerate((0, 5, 13, None)):
        width = 510 if primer is None else 510 - RANGE_COLUMNS[192 + primer]
        for state in range(64):
            boundary = width - RANGE_COLUMNS[64 * column + state]
            for mps in (0, 1):
                for is_mps in (False, True):
                    trace.reset()
                    trace.start(boundary - is_mps)
                    if primer is not None:
                        trace.bin(DECISION, primer)
                    trace.bin(DECISION, state, mps)
                    if not trace.cases['decision', column, state, mps, is_mps]:
                        raise ValueError('directed case missed its requested context, range class, or branch')

    trace.reset()
    trace.start(510)
    trace.start(511)
    trace.start(509)
    trace.bin(TERMINATE)
    # Terminate one consumes no bits. The next nine belong to initialization again.
    trace.start(255)
    trace.bin(BYPASS)
    trace.bin(RESERVED)
    trace.reset()
    trace.start(508)
    trace.bin(DECISION, 63)
    trace.bin(TERMINATE)  # Range 256 before the command, so terminate zero consumes one bit.
    trace.reset()
    trace.start(254)
    trace.bin(BYPASS, bits=repeat(1))
    if not trace.cases['mode', TERMINATE, 1, 0] or not trace.cases['mode', TERMINATE, 0, 1]:
        raise ValueError('directed terminate case coverage failed')
    if not trace.cases['mode', DECISION, 1, 7]:
        raise ValueError('directed max-renormalization case coverage failed')


def randomized(trace, seed):
    rng = Random(seed)
    extra_bits = iter(lambda: rng.getrandbits(1), None)
    for _ in range(128):
        trace.reset()
        context = [(rng.randrange(63), rng.getrandbits(1)) for _ in range(32)]
        trace.start(rng.randrange(510))
        for _ in range(300):
            context_index = rng.randrange(len(context))
            state, mps = context[context_index]
            mode = rng.choices((DECISION, BYPASS, TERMINATE, RESERVED), (71, 22, 6, 1))[0]
            _, updated_state, updated_mps = trace.bin(mode, state, mps, extra_bits)
            if mode == DECISION:
                context[context_index] = updated_state, updated_mps
            if not trace.active:
                trace.start(rng.randrange(510))


def camera_vector_file(manifest, output):
    cases = json.loads(manifest.read_text())['cases']
    if set(cases) != {'I', 'P', 'B'}:
        raise ValueError('expected one I, P, and B camera slice vector')
    with output.open('w') as vector:
        for kind, case in cases.items():
            prefix = bytes.fromhex(case['prefix_oldest_first_hex'])
            offset = case['cabac_start_byte']
            continuation = (manifest.parent / case['continuation_file']).resolve()
            payload = prefix[offset:] + continuation.read_bytes()
            if not 0 <= offset <= len(prefix) == case['prefix_bytes'] <= 18 or len(payload) < 2:
                raise ValueError(f'invalid prefetched extent for {kind} slice')
            if (len(payload) != case['cabac_size'] or crc32(payload) != case['cabac_crc32'] or
                    int.from_bytes(payload[:2], 'big') >> 7 != case['first9_msb']):
                raise ValueError(f'camera parser reference mismatch for {kind} slice')
            print(kind, offset, case['first9_msb'], int(case['prefix_last']), prefix.hex(),
                  json.dumps(str(continuation)), file=vector)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verilator', default='verilator')
    parser.add_argument('--sony-vectors', type=Path, help='Private Sony parser seam vectors.json')
    parser.add_argument('--sony-skip-vectors', type=Path, help='Private Sony first-macroblock skip vectors')
    args = parser.parse_args()
    trace = Trace()
    directed(trace)
    randomized(trace, seed=746461)
    with TemporaryDirectory(prefix='hawkeye-avc-cabac-') as temp:
        build = Path(temp)
        vectors = build / 'vectors.txt'
        trace.write(vectors)
        decoder = build_test(args.verilator, build, 'avc_cabac_bin_decoder')
        for seed in ('0', '11965', '49257'):
            subprocess.run([decoder, vectors, seed], check=True)
        initializer = build_test(args.verilator, build, 'avc_cabac_context_init')
        subprocess.run([initializer], check=True)
        rom = build_test(args.verilator, build, 'avc_cabac_context_rom')
        dump = build / 'coefficients.bin'
        subprocess.run([rom, dump], check=True)
        if sha256(dump.read_bytes()).hexdigest() != COEFFICIENT_TUPLES_SHA256:
            raise ValueError('coefficient ROM output differs from the independent address-by-address reference')
        feeder = build_test(args.verilator, build, 'avc_cabac_slice_feeder_test_top', 'avc_cabac_slice_feeder',
                            'avc_cabac_bin_decoder', 'avc_cabac_context_rom', 'avc_cabac_context_init',
                            '../syntax/avc_cabac_mb_skip')
        arguments = []
        if args.sony_vectors:
            sony = build / 'sony.txt'
            camera_vector_file(args.sony_vectors, sony)
            arguments += ['--camera', sony]
        if args.sony_skip_vectors:
            arguments += ['--first-skip', args.sony_skip_vectors]
        subprocess.run([feeder, *arguments], check=True)
    print(f'{sum(event[0] == "C" for event in trace.events)} bin commands, '
          f'{sum(event[0] == "S" for event in trace.events)} initializations and '
          f'{sum(case[0] == "decision" for case in trace.cases)} distinct decision combinations')


def build_test(verilator, build, module, *dependencies):
    obj = build / module
    subprocess.run([verilator, '--cc', '--exe', '--build', '-Wall', '-j', '2', '--top-module', module, '--Mdir', obj,
                    f'-I{HERE}', *(HERE / f'{source}.sv' for source in (*dependencies, module)),
                    HERE / f'{module}_tb.cpp'],
                   check=True, stdout=subprocess.DEVNULL)
    return obj / f'V{module}'


if __name__ == '__main__':
    main()
