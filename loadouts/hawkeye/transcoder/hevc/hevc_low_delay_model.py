"""Reference construction for fixed-QP Main HEVC IDR/P with one short-term picture."""

import numpy as np

from hevc_cabac_encode import Cabac
from replay_pcm import CTU_BYTES, START_CODE, escape, from_bits, make_prefixes, to_ctus


def p_header(poc):
    # First slice, PPS zero, P slice, 8-bit POC. Inline short-term reference
    # list L0 = previous picture. TMVP and weighting are disabled for the slice.
    bits = "11010" + f"{poc:08b}" + "0" + "010111" + "00" + "00101" + "00101" + "1"
    return START_CODE + escape(b"\x02\x01" + from_bits(bits))


def idr_picture(header, picture, prefixes=None):
    prefixes = make_prefixes() if prefixes is None else prefixes
    coded = bytearray()
    for index, cell in enumerate(picture):
        coded.extend(prefixes[min(index, 63)])
        coded.extend(cell)
    coded.extend(b"\xfe\x40")
    return header + escape(coded)


def ordered_samples(picture):
    return np.frombuffer(to_ctus(picture), dtype=np.uint8).reshape(-1, CTU_BYTES)


def predicted_picture(current, previous, poc):
    cabac = Cabac(predicted=True)
    skips = np.all(current == previous, axis=1)
    for index, skipped in enumerate(skips):
        left = index % 120 != 0 and skips[index - 1]
        above = index >= 120 and skips[index - 120]
        cabac.regular(5 + int(left) + int(above), skipped)
        if not skipped:
            cabac.regular(8, 1)  # intra prediction
            cabac.regular(0, 1)  # 2Nx2N
            cabac.terminate(1)   # PCM
            cabac.finish(trailing=True)
            cabac.bytes.extend(current[index])
            cabac.restart()
        cabac.terminate(index == len(current) - 1)
    cabac.finish(trailing=True)
    return p_header(poc) + escape(cabac.bytes), int(skips.sum())
