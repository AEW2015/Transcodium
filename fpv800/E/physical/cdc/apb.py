#!/usr/bin/env python3
"""Clone an isolated release tree with the unused application CLKOS driving APB.

python3 -B E/physical/cdc/apb.py K/build/release K/build/apb
Use --ip-dir "$PWD/K/build/apb/ip" with K/build/apb/fpga/build.sh.
The shared IP directory is read-only to this stage.
"""
import argparse
import json
from pathlib import Path
import shutil
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cdc.stage import validate,require,digest,APPEND

RELEASE='55ba70240988259456855cacbd83c0d72bdbe0d88cc1ef3bf0936ff44ce8113d'
ORIGINAL='12fb88da66ff6ad51ec2d7a75a4f1ed5f59e4efe1799d460e162fb282d26b04c'
PCIE='cee17ca77855a2015047f7967056fcc5584d720cacd8b2c8ef6c5610dd8f6813'
PDC='''
# Dedicated PCLK. Application PLL 1.5 GHz VCO / 24 = 62.5 MHz.
# Related to DMA and codec, keep all APB interactions with both timed.
create_generated_clock -name apb_clk -source [get_ports osc_125] -divide_by 2 [get_pins {application/application_pll/lscc_pll_inst/gen_no_refclk_mon.u_PLL.PLL_inst/CLKOS}]
set_clock_uncertainty 0.05 [get_clocks apb_clk]
'''

def change(src,patches):
    for old,new in patches:
        require(src.count(old)==1,'Unmatched or repeated input '+old)
        src=src.replace(old,new)
    return src


def clkos(pll):
    require(digest(pll.encode())==ORIGINAL,'Expected original application PLL')
    # Both the divider and zero-degree post divider shift fields encode N-1.
    return change(pll,[('.CLKOS_FREQ_ACTUAL(125.0)', '.CLKOS_FREQ_ACTUAL(62.5)'),
                       ('.DIVOS_ACTUAL_STR("11")','.DIVOS_ACTUAL_STR("23")'),
                       ('.DELB("11")','.DELB("23")')])


def top(src):
    return change(src,[
        ('    // input and APB training logic. The PHY keeps its own AB19 PLL.\n    wire axi_clk;',
         '    // input. CLKOS drives APB at 62.5 MHz. The PHY keeps the AB19 PLL.\n    wire axi_clk, apb_clk;'),
        ('logic [3:0] axi_rst_pipe, sclk_rst_pipe;', 'logic [3:0] axi_rst_pipe, apb_rst_pipe, sclk_rst_pipe;'),
        ('    always_ff @(posedge controller_sclk or negedge board_reset_n)',
         """    always_ff @(posedge apb_clk or negedge board_reset_n)
        if (!board_reset_n) apb_rst_pipe <= 0;
        else apb_rst_pipe <= {apb_rst_pipe[2:0],1'b1};
    always_ff @(posedge controller_sclk or negedge board_reset_n)"""),
        ('    wire sequencer_release_n = ddr_reset_n && sclk_reset_n;',
         '    wire apb_reset_n = apb_rst_pipe[3];\n    wire sequencer_release_n = apb_reset_n && sclk_reset_n;'),
        ('posedge axi_clk or negedge sequencer_release_n','posedge apb_clk or negedge sequencer_release_n'),
        ('.clk_i(axi_clk), .reset_n_i(seq_reset_n)', '.clk_i(apb_clk), .reset_n_i(seq_reset_n)'),
        ('posedge axi_clk or negedge ddr_reset_n)\n        if (!ddr_reset_n) apb_complete',
         'posedge apb_clk or negedge apb_reset_n)\n        if (!apb_reset_n) apb_complete'),
        ('.pclk_i(axi_clk), .preset_n_i(ddr_reset_n)', '.pclk_i(apb_clk), .preset_n_i(apb_reset_n)'),
        ('        .axi_clk,\n','        .axi_clk, .apb_clk,\n')
    ])


def stage(src,dest):
    require(not dest.exists() and not dest.is_symlink(),'Destination must be new')
    require(src not in dest.parents,'No recursive copy')
    validate(src/'rtl')
    ip=src.parent/'ip'
    require(digest((ip/'pcie_ep.sv').read_bytes())==PCIE,'Unreviewed endpoint')
    pdc=(src/'rtl/bridge.pdc').read_text()
    require(digest(pdc.encode())==RELEASE,'Expected release PDC')
    update={
        'ip/pll_250.sv':clkos((ip/'pll_250.sv').read_text()),
        'rtl/board_top.sv':top((src/'rtl/board_top.sv').read_text()),
        'rtl/bridge_top.sv':change((src/'rtl/bridge_top.sv').read_text(),[
            ('output wire axi_clk,','output wire axi_clk, apb_clk,'),
            ('.clkos_o(), .clkos2_o(clk_codec)', '.clkos_o(apb_clk), .clkos2_o(clk_codec)')]),
        'rtl/bridge.pdc':change(pdc,[('# APB and AXI share codec_clk.',
                                      '# AXI uses codec_clk, APB uses CLKOS.')])+PDC,
    }
    shutil.copytree(src,dest,symlinks=False)
    (dest/'ip').mkdir()
    shutil.copyfile(ip/'pcie_ep.sv',dest/'ip/pcie_ep.sv')
    for key,text in update.items():
        path=dest/key
        require(not path.is_symlink() and (not path.exists() or path.stat().st_nlink==1),key)
        path.write_text(text)
    require(digest((ip/'pll_250.sv').read_bytes())==ORIGINAL,'Shared input changed')
    cfg=json.loads((src/'physical.json').read_text())
    cfg.update(apb_mhz=62.5,apb_source='application CLKOS',release_pdc=RELEASE,
               original_pll_sha256=ORIGINAL,apb_stage_sha256=digest(Path(__file__).read_bytes()))
    cfg['staged'].update({Path(n).name:digest((dest/n).read_bytes()) for n in
                          list(update)+['rtl/dma_bench_wide.sv','ip/pcie_ep.sv']})
    (dest/'physical.json').write_text(json.dumps(cfg,indent=2)+'\n')
    return dict(ip_dir=str(dest/'ip'),apb_mhz=62.5,staged=cfg['staged'])


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('release',type=Path)
    p.add_argument('dest',type=Path)
    a=p.parse_args()
    print(json.dumps(stage(a.release.resolve(),a.dest.absolute()),indent=2))
