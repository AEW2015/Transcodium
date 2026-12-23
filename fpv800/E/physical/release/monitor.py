"""Account for the registered BAR predecode in the passive pre-edge status monitor."""
from pathlib import Path
def align(source):
    assert source.count('d.bar_addr == 1 &&')==2 and source.count('    void step() {')==1
    assert source.count('        d.clk = 1;')==1
    return (source.replace('    void step() {','''    // Register data immediately before a clock edge is selected by the
    // previous edge's address. Explicit expect() checks after the edge
    // remain aligned to the newly presented address.
    unsigned sampled_address = ~0u;
    void step() {''').replace('d.bar_addr == 1 &&','sampled_address == 1 &&')
           .replace('        d.clk = 1;','        sampled_address = d.bar_addr;\n        d.clk = 1;'))
if __name__=='__main__':
    root=Path(__file__).resolve().parents[3]
    for a in 'KH':
        dst=root/a/'build/sim-dma/verify/requester.cpp'
        src=root/a/'build/sim-release/verify/requester.cpp'
        data=align(src.read_text())
        assert dst.read_text() in [src.read_text(),data]
        dst.write_text(data)
