"""Offline SHA-256, ABI and synthetic host path tests. Never open the board."""
import ctypes as ct
import hashlib
from importlib import import_module
import json
from pathlib import Path
import struct
import sys
from types import SimpleNamespace

OUT = Path(__file__).resolve().parent
APP = OUT/'fpv800'
sys.path[:0] = [str(APP), str(OUT/'linux')]
W, H = 854, 480
N = W * H * 3 // 2
DMA = 1150976


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(path):
    return hashlib.sha256((OUT/path).read_bytes()).hexdigest()


def verify_build():
    targets = json.loads((OUT/'targets.json').read_text())
    bad = []
    for table in ('sources', 'outputs'):
        for name, expected in targets[table].items():
            actual = digest(name)
            if actual != expected:
                bad.append(f'{name} expected {expected}, saw {actual}')
    require(not bad, '\n'.join(bad))
    meta = dict((k, v.strip()) for k,v in (line.split(':',1) for line in
                (OUT/'modinfo.txt').read_text().splitlines() if ':' in line))
    require(meta['name'] == 'lpc7' and meta['license'] == 'GPL' and
            meta['vermagic'].split()[0] == '7.0.0-48-generic', 'module information')
    for release in targets['release'].values():
        require(meta['srcversion'] == release['srcversion'], 'module source version')
        require(release['modes'] == ['g001c5q15k45j'] and release['input_bytes'] == DMA and
                release['payload_kbps'] == 784, 'profile mismatch')
    import lpc7
    abi = json.loads((OUT/'abi.json').read_text())
    require(abi == dict(ioctl=lpc7.LPC7_FRAME, reset=lpc7.LPC7_RESET,
                        size=lpc7.FRAME.size, input=DMA, output=lpc7.ENVELOPE_BYTES), 'UAPI')
    print('PASS 8 measured host libraries, lpc7.ko, module metadata and Linux frame ABI')
    return dict(outputs=targets['outputs'], compiler_image=targets['image'], abi=abi,
                srcversion=meta['srcversion'], vermagic=meta['vermagic'])


def frames():
    """Compare optimized and reference preparation, including causal state."""
    strength = ct.CDLL(str(APP/'duel/sol/detail.so')).strength
    strength.argtypes, strength.restype = [ct.c_void_p], ct.c_int
    cases = [
        ('mew', 'again/sol/vector/filter-avx2.so', 'pilot/bench/filter.so'),
        ('j', 'pilot/terra/filter.so', 'pilot/terra/oracle.so'),
    ]
    for codes, fast, reference in cases:
        fns = [ct.CDLL(str(APP/name)).adjust for name in (fast, reference)]
        for fn in fns:
            fn.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_int, ct.c_int, ct.c_void_p, ct.c_int]
            fn.restype = None
        for code in codes:
            state = [ct.create_string_buffer(60*107) for _ in fns]
            dst = [ct.create_string_buffer(N) for _ in fns]
            for i in range(6):
                raw = hashlib.shake_128(bytes([i])).digest(N)
                if i < 2:
                    raw = bytes([45 + i]) * (W*H) + raw[W*H:]
                base = strength(raw)
                require(12 <= base <= 16, 'activity code')
                for j, fn in enumerate(fns):
                    fn(raw, dst[j], ord(code), base, state[j], int(i == 0))
                require(dst[0].raw == dst[1].raw and state[0].raw == state[1].raw,
                        f'{code} output or history mismatch at picture {i}')
                require(dst[0].raw[W*H:] == raw[W*H:], 'chroma changed')
                if code == 'j':
                    yield dst[0].raw


def invalid(func, *args):
    try:
        func(*args)
    except ValueError:
        return
    raise RuntimeError('invalid response was accepted')


class Stub:
    """Observe the actual request and return an artificial, padded LPC7 envelope."""
    def __init__(self, api):
        self.api = api
        self.bad_count = False

    def ioctl(self, fd, op, req, mutable):
        api = self.api
        require(fd == -1 and op == api.LPC7_FRAME and mutable is True, 'wrong request')
        src, dst, tag, *fields = api.FRAME.unpack(req)
        require(not any(fields) and tag == self.fid, 'corrupt initial metadata')
        require(ct.string_at(src, DMA) == self.payload[:DMA], 'DMA prefix differs')
        require(ct.string_at(dst, api.ENVELOPE_BYTES) == bytes(api.ENVELOPE_BYTES), 'stale reply')
        # Stub bytes test framing, padding and checksums only. They are not coded video.
        reply = bytearray(api.ENVELOPE_BYTES)
        start = 61440 * 8
        end = start + 16 + 32
        reply[start:start+len(self.tile)] = self.tile
        reply[end-32:end-16] = bytes(range(16))
        struct.pack_into('<QHBBI', reply, end-16, tag, len(self.tile),
                         (tag >> 61) & 1, 160, 0x43383030)
        struct.pack_into('<IIQ', reply, len(reply)-16, 0x37525043, end, 0)
        ct.memmove(dst, bytes(reply), len(reply))
        words = (api.FRAME_BYTES if self.bad_count else DMA)//4
        api.FRAME.pack_into(req, 0, src, dst, tag, 1234, 2, 0, words, len(reply)//4)


def host_test():
    import lpc7
    # Supply only the imports the submitters need for native input. This process
    # has no camera, external demo scripts, device permissions or real ioctl.
    stub = Stub(lpc7)
    sys.modules['C.bench.run'] = SimpleNamespace(lpc7=lpc7, fcntl=stub, np=None,
                                                HostArea480=object, convert=None)
    adapters = {}
    for arch in ('F', 'H'):
        cls = import_module(arch+'.bench.key_policy').KeyPolicy
        policy = cls(period=45, auto_cut=True)
        keys = []
        for index in range(95):
            key = policy.select((W,H), scene_cut=index == 48)
            if key:
                keys.append(index)
            policy.accept((W,H), key)
        require(keys == [0,45,48,93], 'cadence or cut response')
        mod = import_module('pilot.bench.submit'+arch)
        adapters[arch] = (mod.mod, mod.Direct(W,H))
    submitted = hashlib.sha256()
    counts = {'F': 0, 'H': 0}
    for i, native in enumerate(frames()):
        key = i == 0 or i == 4
        cost = 0x5f if i != 3 else 0x59
        index = (1 << 48) | (cost << 40) | (1 << 24) | i
        stub.fid = index | ((33 if key else 1) << 56)
        stub.tile = bytes(range(i, i+13))
        results = {}
        for arch, (adapter, submit) in adapters.items():
            fid = adapter.frame_id(index, W, H, 30, key=key)
            require(fid == stub.fid, 'gain, AQ, cost or key ID')
            stub.payload = adapter.pack(native, W, H)
            require(len(stub.payload) == lpc7.FRAME_BYTES == 3133440, 'allocation length')
            require(stub.payload[DMA-4096:DMA] == b'\x80'*4096, 'trailing neutral page')
            response = submit.submit(-1, native, fid)
            require(response.c2h_words == 131072 and response.dma_ns == 1234, 'completion')
            require(submit.tiler.pack(native).raw == stub.payload, 'tiler differs from Python')
            results[arch] = packet, check = adapter.parse_checked(response.envelope, fid)
            require(packet.endswith(stub.tile) and (packet[2] == 10) == key, 'OBU wrapper')
            require(check == bytes(range(16))[::-1].hex(), 'LAST observation')
            invalid(adapter.parse_checked, response.envelope, fid ^ 1)
            invalid(adapter.parse_checked, response.envelope[:-1], fid)
            counts[arch] += 1
            if i == 0:
                stub.bad_count = True
                invalid(submit.submit, -1, native, fid)
                stub.bad_count = False
        require(results['F'] == results['H'], 'F/H replies diverged')
        submitted.update(stub.payload[:DMA])
    require(counts == {'F': 6, 'H': 6}, 'missing submissions')
    # Reference computed separately from the archived libraries and packer.
    require(submitted.hexdigest() ==
            '3fa27c4ff52ccd8db21a92cd83842bde4ba0e107644bec963c8bb7342885e739',
            'synthetic payload SHA-256')
    return dict(native=[W,H], tested_input_bytes=DMA, synthetic_submissions=counts,
                filter_output_and_history_pairs=24, rejected_bad_replies=26,
                key_indices_for_forced_cut_at_48=keys,
                six_payloads_sha256=submitted.hexdigest())


if __name__ == '__main__':
    result = verify_build()
    result['host'] = host_test()
    result['scope'] = 'Offline synthetic host ABI and byte checks. No device or coded video.'
    result['status'] = 'PASS'
    (OUT/'validation.json').write_text(json.dumps(result, indent=2, sort_keys=True)+'\n')
    info = json.loads((OUT/'targets.json').read_text())
    listed = set(info['sources']) | set(info['outputs']) | {
        'validation.json','abi.c','abi.json','modinfo.txt','targets.json',
        'compile.sh','verify.py','fpv800/D/fast/build/tiler640.cpp'}
    (OUT/'SHA256SUMS').write_text(''.join(f'{digest(name)}  {name}\n' for name in sorted(listed)))
    print('PASS', json.dumps(result['host'], sort_keys=True))
