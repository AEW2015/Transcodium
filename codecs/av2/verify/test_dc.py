"""Check the Q80 model, exact hardware reciprocal and stock transform output."""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'model'))
sys.path.insert(0, str(ROOT.parents[1] / 'boards/scu200/source/camera/imx477/host'))
import dc
import av2_packet


def test_dc():
    assert dc.QINDEX == av2_packet.QINDEX == 80
    for chroma in (False, True):
        for delta in range(-255, 256):
            signed = dc.level(delta, chroma)
            assert dc.residual(signed, chroma) == delta, (delta, chroma, signed)
            mult = abs(delta) * 2675
            mag = (mult + 1002) >> 11 if chroma else (mult + 501) >> 10
            assert signed == (-mag if delta < 0 else mag), (delta, chroma, signed)


def check_avm(path):
    rows = path.read_text().splitlines()
    assert len(rows) == 2000
    seen = set()
    for row in rows:
        p, signed, observed = map(int, row.split())
        assert p in (0, 1) and (p, signed) not in seen
        seen.add((p, signed))
        expected = dc.residual(signed, bool(p))
        assert observed == expected, (p, signed, observed, expected)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--avm', type=Path, help='Text output of tools/check_dc.c')
    args = parser.parse_args()
    test_dc()
    print('AV2_DC_MODEL_PASS deltas=1022')
    if args.avm:
        check_avm(args.avm)
        print('AV2_DC_AVM_PASS levels=2000')
