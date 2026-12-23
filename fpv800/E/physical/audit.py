#!/usr/bin/env python3
"""Read-only verification of LPDDR4 inputs to the direct Radiant CLI."""
from pathlib import Path
import argparse
import csv
from collections import Counter,defaultdict
import json
import re
import subprocess
import strict
from stage import HERE,ROOT,IP,TEST,PART,bus,digest,require


def collect(*paths):
    result=subprocess.run(['tclsh',HERE/'extract.tcl',*paths],capture_output=True,text=True,check=True)
    return [line.split('\t') for line in result.stdout.splitlines()]


def inspect(inputs):
    mapped=inputs.parent
    manifest={}
    for line in (mapped/'inputs.sha256').read_text().splitlines():
        value,name=line.split()
        require(name not in manifest and not Path(name).is_absolute() and '..' not in Path(name).parts,
                f'unexpected input {name}')
        manifest[name]=value
        require(digest(mapped/name)==value,f'input manifest mismatch {name}')
    ordered=(inputs/'sources.f').read_text().split()
    files=set(ordered)
    require(len(files)==len(ordered),'duplicate source')
    require({'map.tcl','inputs/sources.f','inputs/bridge.pdc','inputs/clocks.ldc'} |
            {'inputs/'+n for n in files} <= manifest.keys(),'missing input manifest entries')
    require(digest(inputs/'lpddr4_apb_init_debug.sv')==digest(TEST/'source/lpddr4_apb_init_debug.sv'),
            'APB sequencer differs from hardware tester')
    require({'board_top.sv','bridge_top.sv','lpddr4_apb_init_debug.sv','lpddr4_mc.sv','pll_250.sv'}<=files,'physical IP missing')
    masters=files & {'last_axi.sv','motion_axi.sv'}
    require(len(masters)==1,'exactly one AXI master source expected')
    master=masters.pop()[:-3]
    tester={'pll_aclk_pclk.sv','osc0.sv','lscc_osc.sv'}
    shared=not (tester & files)
    require(not {'last_ram.sv','lpddr4_mc_bb.sv'} & files,'unwanted memory or black box')
    require(digest(inputs/'lpddr4_mc.sv')==digest(IP/'rtl/lpddr4_mc.sv'),'encrypted controller differs')
    require(f'partnumber="{PART}"' in (IP/'lpddr4_mc.ipx').read_text(),'wrong IP part')
    cfg=json.loads((IP/'lpddr4_mc.cfg').read_text())
    require({**cfg,'DDR_IF_TYPE':'LPDDR4','DATA_INTERFACE':'AXI4'}==
            json.loads((TEST/'lpddr4_mc_533mhz_ref.cfg.json').read_text()),'tester config mismatch')
    board=(inputs/'board_top.sv').read_text()
    bridge=(inputs/'bridge_top.sv').read_text()
    require('.CLKOS2_FREQ_ACTUAL(83.333333333)' in (inputs/'pll_250.sv').read_text(),'codec PLL')
    require('.clkos2_o(clk_codec)' in bridge,'wrong CLKOS2 net')
    from cdc import check
    mode=check.inputs(inputs)
    split=mode==check.APB
    if shared:
        if split:
            for token in ('.pclk_i(apb_clk)', '.preset_n_i(apb_reset_n)', '.clk_i(apb_clk)',
                          'wire apb_reset_n = apb_rst_pipe[3];'):
                require(token in board,token)
            require('.clkos_o(apb_clk)' in bridge,'APB clock source')
        else:
            require('.pclk_i(axi_clk)' in board,'.pclk_i(axi_clk)')
            require('.preset_n_i(ddr_reset_n)' in board,'.preset_n_i(ddr_reset_n)')
        for token in ('.aclk_i(axi_clk)', 'wire seq_reset_n = seq_release[7];',
                      '.reset_n_i(seq_reset_n)', '.areset_n_i(ddr_reset_n)'):
            require(token in board,token)
        require('assign axi_clk = clk_codec;' in bridge,'missing CLKOS2 sharing')
        require('assign ddr_app_reset_n = app_reset_n && pll_locked;' in bridge,'application PLL lock')
    else:
        require(tester<=files,'incomplete tester clock set')
        require('CLKOP_FREQ_ACTUAL(150.000000)' in (inputs/'pll_aclk_pclk.sv').read_text(),'wrong user PLL')
    lower=('bridge_top','dma_bench_wide','lpc7_encode','ingress_pair',master)
    fields=bus(IP)
    # Compare each flattened AXI field against independently generated IP ports.
    for module in lower:
        src=(inputs/(module+'.sv')).read_text()
        actual={}
        for line in src.split(');',1)[0].splitlines():
            m=re.match(r'^\s*(input|output)\s+(?:wire|logic)\s+(\[[^\]]+\])?\s*(.+)',line)
            if m:
                for name in re.findall(r'\baxi_\w+',m[3]):
                    actual[name]=(m[1],m[2] or '')
        for direction,width,name,side in fields:
            inverse='output' if direction=='input' else 'input'
            require(actual.get(name)==(inverse,width),f'{module}: AXI direction/width {name}')
            if module!=master:
                require(re.search(r'\.'+name+r'\b',src),f'{module}: missing connection {name}')
            require(f'.{name}_{side}({name})' in board and f'.{name},' in board,f'controller {name}')
    pdc=inputs/'bridge.pdc'
    ldc=inputs/'clocks.ldc'
    commands=collect(ldc,pdc)
    pins={}
    attrs=defaultdict(dict)
    statements=defaultdict(list)
    overrides=[]
    banks={}
    cdc=[]
    clocks=[]
    for cmd,*args in commands:
        if cmd=='ldc_set_location':
            _,ball,port=args
            require(port not in pins and ball not in pins.values(),f'pin conflict on {port} / {ball}')
            pins[port]=ball
        elif cmd=='ldc_set_port':
            _,settings,port=args
            statements[port].append(dict(item.split('=') for item in settings.split()))
            for item in settings.split():
                attr,value=item.split('=')
                old=attrs[port].get(attr)
                if old and value!=old:
                    overrides.append(dict(port=port,attribute=attr,ldc=old,pdc=value))
                attrs[port][attr]=value
        elif cmd=='ldc_set_vcc':
            _,bank,vcc=args
            require(bank not in banks,f'duplicate bank {bank}')
            banks[bank]=float(vcc)
        elif cmd=='set_max_delay' and set(args)&{'axi_clk_150','dma_clk','codec_clk'}:cdc.append(args)
        elif cmd in ('create_clock','create_generated_clock'):clocks.append(args)
    fixture=TEST/'lesson_0/lpddr4_expected_pins.csv'
    with fixture.open() as f:expected=list(csv.DictReader(f))
    require(len(expected)==51 and set(k for k in pins if k.startswith('ddr_'))=={r['port'] for r in expected},'DDR pin count')
    for r in expected:
        port=r['port']
        require(pins[port]==r['expected_ball'] and attrs[port]['IO_TYPE']==r['required_iotype'],port)
        if port.startswith(('ddr_dq','ddr_dmi')):
            require(attrs[port]['TERMINATION']=='60',f'ODT {port}')
    # A subsequent ldc_set_port is a complete I/O buffer declaration.
    # Check the PDC command itself, even where the LDC specified attributes
    # that a per-key merge would incorrectly appear to preserve.
    data_ports=[p for p in pins if p.startswith(('ddr_dq','ddr_dmi'))]
    require(len(data_ports)==40,'data lane count')
    complete=all('TERMINATION' in statements[p][-1] for p in data_ports)
    for p in data_ports:
        io='LVSTLD_I' if p.startswith('ddr_dqs') else 'LVSTL_I'
        expected_io=dict(IO_TYPE=io,DRIVE='8',SLEWRATE='FAST',TERMINATION='60')
        require(statements[p]==[expected_io,expected_io if complete else dict(IO_TYPE=io)],
                'missing or inconsistent data declaration '+p)
    for p in pins:
        if not p.startswith(('ddr_ca_o','ddr_cke_o','ddr_ck_o','ddr_cs_o','ddr_reset_n_o')):continue
        io='LVSTLD_I' if p.startswith('ddr_ck_o') else 'LVSTL_I'
        fast=complete and p.startswith(('ddr_ck_o','ddr_cs_o'))
        require(statements[p][-1]==dict(IO_TYPE=io,DRIVE='8',SLEWRATE='FAST' if fast else 'MED'),
                'unexpected control pad declaration '+p)
    require(banks=={'0':3.3,'1':3.3,'6':3.3,'3':1.1,'4':1.1},'bank voltage')
    require(pins['button_reset_n']=='M3' and pins['link_led_n']=='R5','reset/LED ownership')
    require({'AB18','AB13','AF3','AF5','AF9','AF11'}.isdisjoint(pins.values()),'differential companion reused')
    require(len(cdc)==(2 if shared else 6) and all('-datapath_only' in c for c in cdc),'CDC constraints')
    for source,dest,limit in (('dma_clk','codec_clk','3.850'),('codec_clk','dma_clk','11.850')):
        require(['-datapath_only','-from',source,'-to',dest,limit] in cdc,f'CDC {source} to {dest}')
    require(any(c[1]=='ddr_100mhz_i' and float(c[3])==10 for c in clocks),'refclk timing')
    require(any(c[1:8]==['codec_clk','-source','osc_125','-multiply_by','2','-divide_by','3'] for c in clocks),'codec ratio')
    if split:
        require(any(c[1:6]==['apb_clk','-source','osc_125','-divide_by','2'] for c in clocks),'APB ratio')
    if not shared:
        require(any(c[1]=='axi_clk_150' and c[4:8]==['-multiply_by','5','-divide_by','3'] for c in clocks),'AXI clock ratio')
    # Compare the complete premap commands to the IP SDC, including all
    # command parameters and endpoint expressions in controller scope.
    vendor=(IP/'constraints/constraint.sdc').read_text()
    for t in ('set MAX_BURST_LEN 64','set DATA_CLK_EN 1'):
        require(t in vendor and t in pdc.read_text(),t)
    vbody=vendor.split('if { $radiant(stage) == "premap" } {')[1].rstrip()[:-1]
    scoped=vbody.replace('lscc_lpddr4_mc_inst/','u_lpddr4_mc/lscc_lpddr4_mc_inst/')
    strict_pdc=strict.vendor_clock_text(IP) in pdc.read_text()
    if strict_pdc:
        require(shared,'invalid strict PDC mode')
        scoped=scoped.replace(strict.VENDOR,strict.SCALAR)
    require(scoped in pdc.read_text(),'missing or altered generated timing constraint')
    io=(IP/'constraints/lpddr4_mc.ldc').read_text().replace('pll_refclk_i','ddr_100mhz_i')
    require(io in ldc.read_text(),'missing or altered IP IO constraint')
    return dict(status='PASS_INPUTS_ONLY',part=PART,manifest_sha256=digest(mapped/'inputs.sha256'),
                shared_clock=shared,strict_pdc=strict_pdc,axi_mhz=250/3 if shared else 150,apb_mhz=62.5 if split else (250/3 if shared else 90),
                release_cdc=mode in (check.RELEASE,check.APB),dedicated_apb=split,
                oscillator_conflict=not shared,cmd_mhz=cfg['DDR_CMD_FREQ'],async_axi_port=True,max_burst_len=64,
                physical_inputs={n:manifest['inputs/'+n] for n in
                                 ['board_top.sv','bridge_top.sv','bridge.pdc','clocks.ldc','pll_250.sv','lpddr4_apb_init_debug.sv']},
                pins_csv_sha256=digest(fixture),ipx_sha256=digest(IP/'lpddr4_mc.ipx'),
                controller_sha256=digest(inputs/'lpddr4_mc.sv'),axi_signals=len(fields),axi_modules=lower,
                ddr_pins={p:b for p,b in pins.items() if p.startswith('ddr_')},banks=banks,
                requested_attribute_overrides=overrides,clocks=clocks,cdc=cdc,
                complete_pdc_io=complete,explicit_60ohm_data_ports=40 if complete else 0,
                data_declarations={p:statements[p] for p in ('ddr_dq_io[0]','ddr_dqs_io[0]','ddr_dmi_io[0]')},
                commands=dict(Counter(v[0] for v in commands)),
                limits='Input constraints and wiring only. Review mapping, pad assignments, placement, clocks and timing separately.')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('inputs',type=Path,nargs='?',default=ROOT/'G/build/map2/inputs')
    print(json.dumps(inspect(ap.parse_args().inputs.resolve()),indent=2))
