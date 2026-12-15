"""Exercise all 120 AV2 order hints twice, closed random access and native OBUs."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'model'))
from encoder import Encoder, FRAME, expand, packet


def test_framing():
    for index in (0,1,119):
        for length in (1,120,121,122,123,126,127,128,16376,16377,16378,16379,16384):
            data = bytes([0x52])*length
            stream = packet(data,index)
            for kind in ((2,1,4) if not index else (2,7)):
                size = shift = 0
                while True:
                    v, stream = stream[0], stream[1:]
                    size |= (v & 127) << shift
                    if v < 128:
                        break
                    shift += 7
                assert stream[0] == kind << 2
                assert len(stream) >= size
                if kind in (4,7):
                    assert size == length + (5 if not index else 7)
                    assert stream[size-length:size] == data
                stream = stream[size:]
            assert not stream
    for bad in [(b'', 0), (b'X',-1), (b'X',120)]:
        try:
            packet(*bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def check_gop(avmdec):
    units, expected = [], []
    # Every inter refers to the same key. Under fixed CDFs a short prefix
    # suffices to produce both inter tiles. Reuse each tile under all hints
    # and check AVM pictures individually, including at the key transition.
    for luma in (128, 40):
        base = bytes([luma])*(1920*1080) + bytes([128])*(FRAME-1920*1080)
        patch = bytearray(base)
        for y in range(320,352):
            patch[1920*y+960:1920*y+992] = bytes([220])*32
        model = Encoder()
        frames = [model.encode(src) for src in (base,patch,base)]
        assert model.stable and model.index == 3
        for i in range(120):
            _, tile, _, decoded = frames[0 if not i else 1 if i%2 else 2]
            units.append(packet(tile,i))
            expected.append(decoded)
    with tempfile.TemporaryDirectory(prefix='av2-headers-') as work:
        stream = Path(work)/'native.obu'
        for start in (0,120):
            stream.write_bytes(b''.join(units[start:]))
            h = hashlib.sha256()
            with subprocess.Popen([avmdec,'--i420','--output-bit-depth=8','-o','-',stream],
                                  stdout=subprocess.PIPE) as proc:
                for i, want in enumerate(expected[start:], start):
                    got = proc.stdout.read(len(want))
                    if want != got:
                        j = next((j for j,(a,b) in enumerate(zip(want,got)) if a!=b), len(got))
                        raise ValueError(f"Frame {i}, first differing I420 byte {j}")
                    h.update(got)
                assert proc.stdout.read(1) == b''
                assert proc.wait() == 0
            print(f"AV2_HEADERS_AVM_PASS start={start} pictures={len(units)-start} "
                  f"obu={hashlib.sha256(stream.read_bytes()).hexdigest()} output={h.hexdigest()}")


def check_tier(avmdec):
    # Alternating extremes per block trigger a key every other picture.
    # Mirror the camera's Y and UV padding in each test plane.
    model = Encoder()
    packets, expected = [], []
    for t in range(2):
        blocks = [(20 + 210*((x+y+t) % 2),)*3 for y in range(68) for x in range(120)]
        raw = bytearray(expand(blocks, crop=False))
        offset = 0
        for w, h in ((1920,1088), (960,544), (960,544)):
            offset += w*h
            n = w*(h//136)
            raw[offset-n:offset] = bytes([128])*n
        index, _, native, decoded = model.encode(raw)
        assert index == t
        packets.append(native)
        expected.append(decoded)
    assert model.index == 0
    rate = sum(map(len, packets))*8*15
    assert 12000000 < rate < 30000000
    with tempfile.TemporaryDirectory(prefix='av2-checker-') as work:
        stream = Path(work)/'checker.obu'
        stream.write_bytes(b''.join(packets)*2)
        result = subprocess.run([avmdec,'--i420','--output-bit-depth=8','-o','-',stream],
                                check=True, capture_output=True)
        assert result.stdout == b''.join(expected)*2
        assert b'Warning' not in result.stderr
    print(f'AV2_TIER_AVM_PASS native={[len(p) for p in packets]} bps={rate}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--avmdec', type=Path, default=ROOT/'tools/build/bin/avmdec')
    args = parser.parse_args()
    test_framing()
    check_tier(args.avmdec)
    check_gop(args.avmdec)
