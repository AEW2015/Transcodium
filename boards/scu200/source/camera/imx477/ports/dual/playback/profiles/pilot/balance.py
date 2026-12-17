"""Supplemental test. Reuse the Q152 configuration for the balanced mode only."""
from contextlib import redirect_stdout
from pathlib import Path
from stage import stage, edit
import sys, hashlib, io

def build(src,dest):
    with redirect_stdout(io.StringIO()):
        stage(src,dest)
    p=dest/'probe/rtl/av2_ac_predict.sv'
    # Plusarg 8 preserves the chroma Q152 path with a smaller inter luma
    # dead zone on scan positions 1..5. Key luma stays at the original cutoff.
    edit(p,'uv_mode>7)', 'uv_mode>8)')
    edit(p,'Expected +uv=0..7','Expected +uv=0..8')
    edit(p,'uv_mode==5 ?', '(uv_mode==5 || uv_mode==8) ?')
    edit(p,'uv_mode>5)', '(uv_mode>5 && uv_mode!=8))')
    edit(p,'uv_mode==7 && pos<=6','(uv_mode==7 || uv_mode==8) && pos<=6')
    for file in sorted(p for p in dest.rglob('*') if p.is_file()):
        print(hashlib.sha256(file.read_bytes()).hexdigest(),file.relative_to(dest),sep='  ')

if __name__=='__main__':
    build(*map(Path,sys.argv[1:]))
