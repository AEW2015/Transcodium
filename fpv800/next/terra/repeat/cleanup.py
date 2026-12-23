"""Remove only the private, generated copy of the simulation tools and inputs."""
from pathlib import Path
import hashlib,shutil
p=Path(__file__).resolve().parent
q=p/'work'
if not q.exists():raise SystemExit(0)
assert __debug__ and q.is_dir() and not q.is_symlink()
allowed={'files.f','obj','verilate.log'}
for manifest in ('inputs.sha256','binary.sha256'):
    for line in (p/manifest).read_text().splitlines():
        sha,name=line.split()
        assert not (q/name).is_symlink() and hashlib.sha256((q/name).read_bytes()).hexdigest()==sha
        allowed.add(name)
assert {x.name for x in q.iterdir()}<=allowed
assert not any(x.is_symlink() for x in q.rglob('*'))
shutil.rmtree(q)
