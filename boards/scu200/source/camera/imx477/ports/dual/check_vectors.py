"""Compare the cam8 synthetic run with AV1 goldens and the AV2 block model."""
from hashlib import sha256
import json
from pathlib import Path
import sys

from vectors import pictures

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]/'host'))
sys.path.insert(0, str(HERE.parents[6]/'codecs/av2/model'))
from ac_encoder import ACEncoder
from cam8 import MOTION_PROFILES, BURST_PROFILES, DETAIL_PROFILES, PROFILE_ADAPTIVE, recorded_profile
from av2_benchmark import RAW_BYTES, VISIBLE_BYTES, packets, require

# Pinned combined AV1 C oracle, including complete native packet headers
# and the visible libdav1d decode. No local AV1 experiment tree is needed.
AV1_NATIVE = '9926d57b1ddc5187c8ac27aaceacc3f600c392e94716f9b230e8940294a37db6'
AV1_VISIBLE = 'c0be3d1b309c6bb553d206d29b25eccc1ca0b9d952173b6429425ad1aa82bbb1'


def check(folder):
    data = json.loads((folder/'capture.json').read_text())
    require(data['source'] == 'cam8 Verilator' and data['count'] == 8, 'Expected simulated vectors')
    profile = recorded_profile(data)
    model = ACEncoder(motion=profile in MOTION_PROFILES, burst=profile in BURST_PROFILES,
                      detail=profile in DETAIL_PROFILES, adaptive=profile == PROFILE_ADAPTIVE)
    native, visible = sha256(), sha256()
    av1 = packets(folder/'AV01.ivf', 'AV01', 8)
    av2 = packets(folder/'AV02.ivf', 'AV02', 8)
    with ((folder/'reference.i420').open('rb') as raw,
          (folder/'AV01/decoded.i420').open('rb') as left,
          (folder/'AV02/decoded.i420').open('rb') as right):
        for i, (source, p, q) in enumerate(zip(pictures(), av1, av2, strict=True)):
            require(raw.read(RAW_BYTES) == source, f'Source differs at {i}')
            native.update(p)
            visible.update(left.read(VISIBLE_BYTES))
            idx, _, encoded, decoded = model.encode(source)
            require(data['rows']['AV01'][i]['key'] == (i == 0), f'AV1 key mismatch at {i}')
            require(data['rows']['AV02'][i]['key'] == (idx == 0), f'AV2 key mismatch at {i}')
            require(q == encoded and right.read(VISIBLE_BYTES) == decoded, f'AV2 mismatch at {i}')
        require(not (raw.read(1) or left.read(1) or right.read(1)), 'Unexpected trailing pictures')
    require(native.hexdigest() == AV1_NATIVE and visible.hexdigest() == AV1_VISIBLE,
            'AV1 native packets or decoded pictures changed')
    print('CAM8_VECTORS_PASS frames=8')


if __name__ == '__main__':
    check(Path(sys.argv[1]))
