"""Positive and negative tests for staging and the candidate-only digest rule."""
import difflib
import json
from pathlib import Path
import tempfile
from stage import *
from review_f import map_control, normalized_dma, NORMALIZED, AUDIT, CONTROL

def rejects(callback, *args):
    try:
        callback(*args)
    except ValueError:
        return
    raise RuntimeError('Unexpected acceptance')

def main():
    if not __debug__:
        raise RuntimeError('Checks require Python assertions')
    assert digest((ROOT/'review/audit.py').read_bytes()) == AUDIT
    controls = (ROOT/'review/control.json').read_bytes()
    assert digest(controls) == CONTROL
    control = json.loads(controls)
    with tempfile.TemporaryDirectory(dir=HERE) as folder:
        rtl = Path(folder)
        for name in ('dma_bar.sv',DMA):
            (rtl/name).write_bytes((BASE/name).read_bytes())
        orig = (rtl/DMA).read_bytes()
        rejects(map_control, rtl, control)
        assert apply(rtl) == AFTER
        tested = (rtl/DMA).read_bytes()
        assert (HERE/'predecode.patch').read_text() == ''.join(difflib.unified_diff(
            orig.decode().splitlines(True), tested.decode().splitlines(True),
            fromfile='a/'+DMA, tofile='b/'+DMA))
        adapted = map_control(rtl, control)
        assert adapted == {**control,'r16z_dma':NORMALIZED}
        assert normalized_dma(tested) != control['r16z_dma']
        assert normalized_dma(orig) == control['r16z_dma']
        rejects(apply, rtl)
        rejects(map_control, rtl, {**control,'r16z_dma':NORMALIZED})
        for illegal in (
            tested.replace(b"10'd14;", b"10'd15;"),
            tested.replace(b" && !pilot_meta && !split;",b";"),
            tested.replace(b"bar_addr == 8 &&",b"bar_addr == 9 &&"),
            tested+b'\n',
        ):
            (rtl/DMA).write_bytes(illegal)
            rejects(map_control, rtl, control)
        (rtl/DMA).write_bytes(tested)
        (rtl/'dma_bar.sv').write_bytes((rtl/'dma_bar.sv').read_bytes()+b'\n')
        rejects(map_control, rtl, control)
        (rtl/DMA).write_bytes(orig)
        rejects(apply, rtl)
        assert (rtl/DMA).read_bytes()==orig
        assert (ROOT/'review/control.json').read_bytes()==controls
    print('PASS frozen candidate, original R16Z check, mutation rejection, isolated staging')

if __name__ == '__main__':
    main()
