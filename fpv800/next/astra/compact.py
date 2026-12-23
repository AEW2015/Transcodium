"""Discard only private, reproducible Verilator intermediate files."""
from pathlib import Path
import hashlib,shutil
here=Path(__file__).resolve().parent
for m in ['runtime','sweep','fixed9','fixed8','gate']:
    d=here/'build'/m
    gen=d/'obj'
    if not gen.exists():continue
    assert gen.resolve()==gen and gen.parent==d
    expected=(d/'binary.sha256').read_text().split()[0]
    for file in [gen/'Vcore',d/'Vcore']:
        assert hashlib.sha256(file.read_bytes()).hexdigest()==expected
    assert (gen/'Vcore.mk').is_file() and (gen/'Vcore.cpp').is_file()
    shutil.rmtree(gen)
