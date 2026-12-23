"""Copy only pinned inputs to the new, self-contained build directory."""
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open('xb') as stream:
        stream.write(src.read_bytes())


def stage(out, image):
    targets = json.loads((HERE/'targets.json').read_text())
    if targets['image'] != image:
        raise SystemExit('Compiler image mismatch. Expected '+targets['image']+', saw '+image)
    for name, expected in targets['sources'].items():
        if Path(name).is_absolute() or '..' in Path(name).parts:
            raise SystemExit('Invalid source path')
        path = (HERE if name.startswith('driver/') else ROOT) / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise SystemExit('Source SHA-256 mismatch for '+name)
        copy(path, out/name)
    for name in ['compile.sh', 'verify.py', 'abi.c', 'targets.json']:
        copy(HERE/name, out/name)
    # Match C/fast/build.sh D without modifying either checkout directory.
    tiler = (out/'fpv800/C/fast/tiler.cpp').read_bytes()
    if tiler.count(b'dest+=384') != 1:
        raise SystemExit('unexpected tiler layout')
    d = out/'fpv800/D/fast/build'
    d.mkdir()
    (d/'tiler640.cpp').write_bytes(tiler.replace(b'dest+=384', b'dest+=640'))


if __name__ == '__main__':
    stage(Path(sys.argv[1]), sys.argv[2])
