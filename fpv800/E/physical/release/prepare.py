"""Independent statistics CDC release for the AXI and DMA registers."""
from pathlib import Path
import sys,hashlib,shutil,json
ROOT=Path(__file__).resolve().parents[3]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
ORIG='78882e7ce151f0a97eb4d59bad28ee033b09bc91cda8b273d63921f834932b20'
def patch(p):
    assert sha(p)==ORIG
    s=p.read_text()
    def sub(x,y):
        nonlocal s
        assert s.count(x)==1,x
        s=s.replace(x,y)
    sub('    reg [255:0] ddr_latched, ddr_sent;','''    // Assert from the common reset, release each stats bank locally.
    // The streaming CDC below has its own source and sink release stages.
    (* async_reg="true", syn_preserve=1 *) reg [2:0] stats_source_rst_pipe, stats_sink_rst_pipe;
    always @(posedge axi_clk or negedge stats_reset_n)
        if (!stats_reset_n) stats_source_rst_pipe <= 0;
        else stats_source_rst_pipe <= {stats_source_rst_pipe[1:0],1'b1};
    always @(posedge clk or negedge stats_reset_n)
        if (!stats_reset_n) stats_sink_rst_pipe <= 0;
        else stats_sink_rst_pipe <= {stats_sink_rst_pipe[1:0],1'b1};
    reg [255:0] ddr_latched, ddr_sent;''')
    sub('''always @(posedge axi_clk or negedge stats_reset_n)
        if (!stats_reset_n) begin''','''always @(posedge axi_clk or negedge stats_source_rst_pipe[2])
        if (!stats_source_rst_pipe[2]) begin''')
    sub('''always @(posedge clk or negedge stats_reset_n)
        if (!stats_reset_n) ddr_latched''','''always @(posedge clk or negedge stats_sink_rst_pipe[2])
        if (!stats_sink_rst_pipe[2]) ddr_latched''')
    return s
def prepare(a):
    assert a in ('H','K')
    base=ROOT/a/'build'
    bench=ROOT/('J/ddr/build' if a=='K' else 'E/ddr/matched/build/shared-H')
    tree=base/'release'
    sim=base/'sim-release'
    for p,q in ((base/'staged',tree),(bench/'rtl',sim/'rtl'),(bench/'verify',sim/'verify')):
        shutil.copytree(p,q)
    for folder in [tree,sim]:
        dst=folder/'rtl/dma_bench_wide.sv'
        dst.write_text(patch(dst))
    assert sha(dst)==sha(tree/'rtl/dma_bench_wide.sv')
    print(a,sha(dst))
if __name__=='__main__':
    for a in sys.argv[1]:prepare(a)
