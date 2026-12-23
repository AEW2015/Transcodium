"""Borrow the immutable H harness and stage all build products locally."""
from pathlib import Path
import sys,runpy
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
OLD=ROOT/'next/terra'
if __name__=='__main__':
    sys.path.insert(0,str(OLD))
    import stage,directional
    assert stage.ROOT==ROOT and directional.HERE==OLD
    stage.HERE=HERE
    sys.argv=['harness.py','mixcdef']
    runpy.run_path(str(OLD/'harness.py'),run_name='__main__')
