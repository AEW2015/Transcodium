#!/usr/bin/env python3
"""Assemble the board-facing LPDDR4 hardware in a generated encoder RTL tree."""
from pathlib import Path
import argparse
from hashlib import sha256
import json
import re
import shutil
import xml.etree.ElementTree as ET

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
IP=ROOT/'G/build/industrial/lpddr4_mc'
TEST=Path.home()/'lattice/examples/certuspro-nx-pcie/lpddr4_tester'
PART='LFCPNX-100-9LFG672I'
PINS="""    input wire ddr_100mhz_i,
    output wire [0:0] ddr_ck_o, ddr_cke_o, ddr_cs_o,
    output wire [5:0] ddr_ca_o,
    output wire ddr_reset_n_o,
    inout wire [31:0] ddr_dq_io,
    inout wire [3:0] ddr_dqs_io, ddr_dmi_io,
"""
CLOCKS="""
# DDR board oscillator on AB19. The user PLL separately uses the 90 MHz OSC.
create_clock -name ddr_100mhz_i -period 10.000 [get_ports ddr_100mhz_i]
"""
SYNC="""
# Asynchronous FIFO data, Gray pointers and reset-release handshakes.
# Bound both directions to less than either clock period. The statistics
# snapshot crosses AXI -> DMA in addition to the four AXI/codec FIFOs.
set_max_delay -datapath_only -from [get_clocks codec_clk] -to [get_clocks axi_clk_150] 6.500
set_max_delay -datapath_only -from [get_clocks axi_clk_150] -to [get_clocks codec_clk] 6.500
set_max_delay -datapath_only -from [get_clocks dma_clk] -to [get_clocks axi_clk_150] 3.850
set_max_delay -datapath_only -from [get_clocks axi_clk_150] -to [get_clocks dma_clk] 3.850
"""


def require(cond,msg):
    if not cond:raise ValueError(msg)


def sub(s,old,new):
    require(s.count(old)==1,f'Expected exactly one {old!r}')
    return s.replace(old,new)


def digest(path):return sha256(path.read_bytes()).hexdigest()


def bus(ip):
    text=(ip/'rtl/lpddr4_mc_bb.sv').read_text()
    fields=re.findall(r'^\s*(input|output)\s+(\[\d+:0\])?\s*(axi_\w+)_(i|o)\s*;',text,re.M)
    require(len(fields)==31,'Expected all 31 AXI signals')
    require(len(set(f[2] for f in fields))==31,'duplicate AXI signal')
    return fields


def wrap(top,bridge,ip):
    fields=bus(ip)
    mcu='\n'.join(f'        .{name}_{side}({name}),' for _,_,name,side in fields)
    wires=''.join(f'    wire {width} {name};\n' for _,width,name,_ in fields)
    ports='    input wire axi_clk, ddr_reset_n, ddr_trained,\n    output wire ddr_fault, ddr_app_reset_n,\n'
    for direction,width,name,side in fields:
        require(side==direction[0],f'bad direction {name}')
        direction='output' if direction=='input' else 'input'
        ports+=f'    {direction} wire {width} {name},\n'
    names=['axi_clk','ddr_reset_n','ddr_trained','ddr_fault']+[f[2] for f in fields]
    wrapper=sub((HERE/'wrapper.svh').read_text(),'        // AXI_PORTS',mcu)
    marker='    output wire       link_led_n'
    top=sub(top,marker,PINS+marker)
    top=sub(top,'    bridge_top #(',wires+wrapper+'\n    bridge_top #(')
    top=sub(top,'        .link_led_n(link_led_n)',
            ''.join(f'        .{name},\n' for name in names+['ddr_app_reset_n'])+'        .link_led_n(link_led_n)')
    bridge=sub(bridge,marker,ports+marker)
    bridge=sub(bridge,'    wire app_reset_n;','    wire app_reset_n;\n    assign ddr_app_reset_n = app_reset_n;')
    bridge=sub(bridge,'                .codec_clk(clk_codec),',
               ''.join(f'                .{name},\n' for name in names)+'                .codec_clk(clk_codec),')
    return top,bridge


def constraints(ip,test):
    # The direct map CLI has no IPX scope. Preserve every generated pin
    # attribute and pre-map timing command with the exact instance prefix.
    ldc=(ip/'constraints/lpddr4_mc.ldc').read_text()
    sdc=(ip/'constraints/constraint.sdc').read_text()
    require('set DATA_CLK_EN 1' in sdc and 'set AXI_DATA_WIDTH 256' in ldc,'AXI configuration')
    require(sdc.count('if { $radiant(stage) == "premap" } {')==1,'unexpected SDC stage')
    premap,body=sdc.split('if { $radiant(stage) == "premap" } {')
    require(body.rstrip().endswith('}'),'SDC missing end')
    body=body.rstrip()[:-1].replace('lscc_lpddr4_mc_inst/','u_lpddr4_mc/lscc_lpddr4_mc_inst/')
    timing='\n# Start scoped LPDDR4 IP premap commands.\n'+premap+body+'\n# End LPDDR4 IP.\n'
    io='\n# LPDDR4 MC pin attributes at top scope.\n'+ldc.replace('pll_refclk_i','ddr_100mhz_i')
    source=(test/'source/certuspro_lpddr4_step1.pdc').read_text()
    # Keep tester DQ bit ordering and memory iobuf overrides. No UART, LED
    # bank, restart button or duplicate device-level configuration.
    pins='\nldc_set_vcc -bank 3 1.1\nldc_set_vcc -bank 4 1.1\n'
    pins+=source[source.index('# 100 MHz DDR reference'):source.index('# Wrapper-level timing exceptions')]
    clk=source[source.index('# Lesson 10 AXI clock'):source.index('# First stage of board-wrapper')]
    clk=clk.replace('axi_clk_135','axi_clk_150')
    require('-multiply_by 5 -divide_by 3' in clk,'expected Lesson 10 AXI clock')
    # Limit tester exceptions to its own first-stage synchronizers and PHY.
    exceptions='\nset_false_path -to [get_pins {axi_*_sync_reg[0].ff_inst/DF}]\n'
    exceptions+='set_false_path -to [get_pins {u_apb_init_debug/*_sync_q_reg[0].ff_inst/DF}]\n'
    phy=source[source.index('# Generated-controller PHY reset'):source.index('puts "certuspro_lpddr4_step1.pdc: Completed"')]
    exceptions+=phy.replace('-hierarchical {*u_', '-hierarchical {*u_')
    return CLOCKS+io,pins+clk+timing+exceptions+SYNC


def apply(rtl_path,ip=IP,test=TEST,shared_clock=False,strict_pdc=False):
    rtl=Path(rtl_path).resolve()
    require(rtl.name=='rtl' and rtl.parent.name=='staged','expected a private staged/rtl tree')
    fpga=rtl.parent/'fpga'
    require(ip.is_dir() and test.is_dir(),'missing industrial controller or tester')
    ipx=ET.parse(ip/'lpddr4_mc.ipx').getroot()
    require(ipx.attrib.get('partnumber')==PART and ipx.attrib.get('version')=='2.5.0','wrong DDR IP')
    cfg=json.loads((ip/'lpddr4_mc.cfg').read_text())
    baseline=json.loads((test/'lpddr4_mc_533mhz_ref.cfg.json').read_text())
    require(dict(DDR_IF_TYPE='LPDDR4',DATA_INTERFACE='AXI4',**cfg)==baseline,'LPDDR config mismatch')
    support=test/'ip/lpddr4_mc/eval'
    sources={
        'lpddr4_apb_init_debug.sv':test/'source/lpddr4_apb_init_debug.sv',
        'pll_aclk_pclk.sv':support/'pll_aclk_pclk.v',
        'lscc_osc.sv':support/'traffic_gen/lscc_osc.v',
        'osc0.sv':support/'traffic_gen/osc0.v',
        'lpddr4_mc.sv':ip/'rtl/lpddr4_mc.sv',
    }
    require('CLKOP_FREQ_ACTUAL(150.000000)' in sources['pll_aclk_pclk.sv'].read_text(),'AXI PLL')
    board,bridge=wrap((rtl/'board_top.sv').read_text(),(rtl/'bridge_top.sv').read_text(),ip)
    clocks,pdc=constraints(ip,test)
    if shared_clock:
        from shared import adapt
        board,bridge,pdc=adapt(board,bridge,pdc,sources,sub)
    if strict_pdc:
        require(shared_clock,'--strict-pdc requires --shared-clock')
        import strict
        pdc=strict.adapt((rtl/'bridge.pdc').read_text()+pdc,ip,sub)
    manifest=(rtl/'rtl.f').read_text()
    require(not set(sources).intersection(manifest.splitlines()),'DDR sources already present')
    for name,src in sources.items():shutil.copyfile(src,rtl/name)
    (rtl/'board_top.sv').write_text(board)
    (rtl/'bridge_top.sv').write_text(bridge)
    (rtl/'rtl.f').write_text(manifest.rstrip()+'\n'+'\n'.join(sources)+'\n')
    with (rtl/'bridge.pdc').open('w' if strict_pdc else 'a') as f:f.write(pdc)
    with (fpga/'clocks.ldc').open('a') as f:f.write(clocks)
    extra=[ip/'lpddr4_mc.ipx',ip/'lpddr4_mc.cfg',ip/'constraints/constraint.sdc',
           ip/'constraints/lpddr4_mc.ldc',test/'source/certuspro_lpddr4_step1.pdc',HERE/'stage.py',HERE/'wrapper.svh']
    if shared_clock:extra.append(HERE/'shared.py')
    if strict_pdc:extra.extend([HERE/'strict.py',ip/'eval/constraint.pdc'])
    report=dict(part=PART,axi_mhz=250/3 if shared_clock else 150,
                apb_mhz=250/3 if shared_clock else 90,cmd_mhz=533,config=cfg,
                sources={str(p):digest(p) for p in [*sources.values(),*extra]},
                staged={p.name:digest(p) for p in [rtl/x for x in [*sources,'board_top.sv','bridge_top.sv','rtl.f','bridge.pdc']]+[fpga/'clocks.ldc']})
    (rtl.parent/'physical.json').write_text(json.dumps(report,indent=2)+'\n')
    return report


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('rtl',type=Path)
    ap.add_argument('--ip',type=Path,default=IP)
    ap.add_argument('--tester',type=Path,default=TEST)
    ap.add_argument('--shared-clock',action='store_true',help='reuse application PLL CLKOS2 for AXI and APB')
    ap.add_argument('--strict-pdc',action='store_true',help='IP uncertainty constraints and Synplify scalar pin')
    a=ap.parse_args()
    print(json.dumps(apply(a.rtl,a.ip,a.tester,a.shared_clock,a.strict_pdc)['staged'],indent=1))
