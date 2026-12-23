"""Remove this experiment's scratch compiler products and temporary streams only."""
from pathlib import Path
import hashlib,json,shutil
base=Path(__file__).resolve().parent
d=base/'build'
if not d.exists():raise SystemExit(0)
assert __debug__ and not d.is_symlink() and not any(x.is_symlink() for x in d.rglob('*'))
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
assert {p.name for p in d.iterdir()}<={'mixcdef','streams','filter','first.cpp','first.so','reference.so','seams.inc'}
for f in (d/'streams').glob('*'):
    assert f.suffix=='.obu'
    assert digest(f)==json.loads((base/'results'/f.stem/'results.json').read_text())['obu_sha256']
if (d/'filter').is_dir():assert not list((d/'filter').iterdir())
if (d/'mixcdef').is_dir():
    expected={'obj','verilate.log','files.f'}
    for m in ('inputs.sha256','binary.sha256'):
        for line in (base/m).read_text().splitlines():
            h,f=line.split()
            assert digest(d/'mixcdef'/f)==h
            expected.add(f)
    assert {p.name for p in (d/'mixcdef').iterdir()}<=expected
shutil.rmtree(d)
