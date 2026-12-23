"""Independent mapped-netlist and timing evidence for the optional release PDC."""
from pathlib import Path
import re
from .stage import RTL,RESET,BOUND,FIFO,require,digest,validate
from .apb import RELEASE,PCIE

APB='dec41bc3af58d1898b9871161b5c978bb16a66113a4ec723a7c2fd8ec88c47f9'
DMA='084ebf610f0fa24210d7cada876a2ab5f125fc37070b5757dfa7c3c548a0282b'
RESULT_FIFO='a57d571601b8a0d67bc357f30fac71d77df19881e3f61bd06489ff1964e64011'
APB_FILES={
    'board_top.sv':'0c9ef1eb31e9444adb4b74cb748e4ab1c712d5e00883023af6ce96e2f8cc290f',
    'bridge_top.sv':'b9c62d48b368b6d7925672b15eaf45cb08da858b7443825b6feb5e6a3959773c',
    'pll_250.sv':'1ba6eb56dd98583b465549cfbf3ea1152c087ea63de31aa5084da5097177865e',
    'bridge.pdc':APB
}
# Reviewed as one pair on the map5 DMA base. Neither file alone is sufficient.
NEAR_TX={
    'board_top.sv':'022311df6d15b48ab84d97b15feba2b8cdcefa7549c5aa7abf9856c6fd8eeffb',
    'bridge_top.sv':'0f3828088ecfc9c0bd2ae2994520e9de15540af0011514c55b350096f3e2c9e4'
}


def near_tx(files):
    matches=[files.get(name)==expected for name,expected in NEAR_TX.items()]
    require(all(matches) or not any(matches),'Incomplete APB reset and TX pair')
    return all(matches)


def inputs(folder):
    pdc=digest((folder/'bridge.pdc').read_bytes())
    near=near_tx({n:digest((folder/n).read_bytes()) for n in NEAR_TX})
    if near:
        require(pdc==APB and digest((folder/'dma_bench_wide.sv').read_bytes())==DMA,
                'APB head and TX changes require the dedicated APB and distributed DMA variant')
    if pdc==RELEASE:
        validate(folder)
    elif pdc==APB:
        approved={**RTL,**APB_FILES,'pcie_ep.sv':PCIE}
        if near:approved.update(NEAR_TX)
        if digest((folder/'dma_bench_wide.sv').read_bytes())==DMA:
            approved.update({'dma_bench_wide.sv':DMA,'result_cdc.sv':RESULT_FIFO})
        for name,expected in approved.items():
            require(digest((folder/name).read_bytes())==expected,'Unreviewed APB input '+name)
    else:
        require(digest((folder/'dma_bench_wide.sv').read_bytes()) not in (DMA,RTL['dma_bench_wide.sv']),
                'Statistics reset revision without release PDC')
    return pdc


def unique(pattern,src):
    found=re.findall(pattern,src,flags=re.M)
    require(len(found)==1,'Expected unique '+pattern)
    return found[0]


def module(vm,name):
    start=vm.index('module '+name+' (')
    return vm[start:vm.index('endmodule',start)]


def reg_bank(vm,name):
    result={}
    for match in re.finditer(r'  FD1P3DX \\'+re.escape(name)+r'\[(\d+)\] +\(\n([^;]+)\n\);',vm):
        index=int(match[1])
        require(index not in result,'Duplicate bit '+name)
        result[index]=dict(re.findall(r'\.(\w+)\(([^)]+)\)',match[2]))
    return result


def shift(region,name,clock,stages,reset):
    bank=reg_bank(region,name+'_reg')
    require(set(bank)==set(range(stages)),'Release length '+name)
    for index,row in bank.items():
        source='VCC' if index==0 else f'{name}[{index-1}]'
        require(row==dict(D=source,Q=f'{name}[{index}]',SP='VCC',CK=clock,CD=reset),
                'Release topology '+name+' '+str(index))
    return dict(clock=clock,async_clear=reset,stages=stages)


def response(vm,split):
    # Hierarchy and primitive pins in the synthesis netlist. No model of
    # protected controller logic is needed for the physical crossing checks.
    wrapper=unique(r'^  (\w+) \\ASYNC\.u_resp_fifo +\(',vm)
    body=module(vm,unique(r'^  (\w+) u_fifo_dc +\(',module(vm,wrapper)))
    require(body.count('DPR16X4 ')==1 and 'DPR16X4 mem_ram (' in body,'B payload RAM')
    for port in ('.DO(mem[3:0])','.DI(wr_rsp_id[3:0])','.WCK(sclk_o)'):
        require(port in body,'B payload '+port)
    def bank(name):
        cells=reg_bank(body,name)
        require(set(cells)==set(range(4)),'B channel width '+name)
        return cells
    consumer='aclk_i' if split else 'pclk_i'
    for bit,reg in bank('genblk17.async.out_buffer').items():
        require(reg['D']==f'mem[{bit}]' and reg['SP']=='rd_fifo_en_w' and reg['CK']==consumer
                and reg['Q']==f'rsp_fifo_rddata[{bit}]', 'B response capture bit '+str(bit))
    for family,pointer,src,dst in [('wr','wp','sclk_o',consumer),('rd','rp',consumer,'sclk_o')]:
        gray=bank(family+'_encode_async.'+family+'_grey_sync_r')
        a,b=[bank(pointer.upper()+'_RA.'+pointer+'_sync'+str(i)+'_r') for i in (1,2)]
        for bit in gray:
            require(gray[bit]['CK']==src and a[bit]['CK']==b[bit]['CK']==dst and
                    gray[bit]['Q']==a[bit]['D'] and a[bit]['Q']==b[bit]['D'] and
                    a[bit]['SP']==b[bit]['SP']=='VCC', 'B FIFO pointer '+family+' '+str(bit))
    return dict(storage='1 DPR16X4',source='sclk_o',sink=consumer,output_registers=4,
                gray_pointer_bits_each=4,sync_stages=2,bound_ns=5)


def near_release(top):
    """Check the asynchronous clear cone and APB-only release including polarity."""
    head=shift(top,'apb_rst_head','apb_clk',2,'board_reset_n_i')
    # The active-low RTL reset becomes an active-high CD on each FD1P3DX.
    # Verify the driver by connectivity, independent of synthesis instance names.
    local=unique(r'^\s*INV\s+\S+\s*\(\s*\.A\(apb_rst_head\[1\]\),\s*\.Z\((\S+?)\)\s*\);',top)
    require(len(re.findall(r'\.CD\('+re.escape(local)+r'\)',top))==4,'APB local clear fanout')
    pipe=shift(top,'apb_rst_pipe','apb_clk',4,local)
    for net,ports,init in (
        ('board_reset_n_i',('perst_n_c','button_reset_n_c',r'\application.pll_locked',
                            r'\application.cfg_response.reset_q'),'0x7FFF'),
        ('sequencer_release_n_i',('apb_rst_pipe[3]','sclk_rst_pipe[3]','GND','GND'),'0x7777')):
        ins=''.join(r'\s*\.'+p+r'\('+re.escape(src)+r'\s*\),' for p,src in zip('ABCD',ports))
        pattern=(r'^\s*LUT4\s+(\S+)\s*\('+ins+r'\s*\.Z\('+net+r'\)\s*\);\s*'
                 r'defparam\s+\1\s*\.INIT="'+init+r'";')
        unique(pattern,top)
    require(top.count('.preset_n_i(apb_rst_pipe[3])')==1,
            'Controller PCLK release must come from the last APB stage')
    return {'apb_rst_head':head,'apb_rst_pipe':pipe}


def topology(vm,split,stats=True,near=False):
    top=module(vm,'bridge_top_x4')
    reset={
        'sclk_rst_pipe':shift(top,'sclk_rst_pipe','controller_sclk',4,'board_reset_n_i'),
        'axi_rst_pipe':shift(top,'axi_rst_pipe','axi_clk',4,'board_reset_n_i'),
        'seq_release':shift(top,'seq_release','apb_clk' if split else 'axi_clk',8,'sequencer_release_n_i')
    }
    if near:
        require(split,'APB head requires dedicated PCLK')
        reset.update(near_release(top))
    elif split:reset['apb_rst_pipe']=shift(top,'apb_rst_pipe','apb_clk',4,'board_reset_n_i')
    require(re.search(r'FD1P3IX \\cfg_response\.reset_q +\(\n[^;]*\.CK\(clk250\)',vm),'Source clock of reset_q')
    require(r'\application.cfg_response.reset_q ' in top,'Application reset origin')
    payload={}
    if stats:
        # Limit searches to the existing, uniquely named engine register group.
        i=vm.index(r'\ddr_sent_reg[0]')
        engine=vm[vm.rindex('module ',0,i):vm.index('endmodule',i)]
        for side,clk,name in [('source','codec_clk','ddr_sent'),('sink','clk','ddr_latched')]:
            pipe='stats_'+side+'_rst_pipe'
            reset[pipe]=shift(engine,pipe,clk,3,'stats_reset_n_i')
            cells=reg_bank(engine,name+'_reg')
            require(set(cells)==set(range(256)),'Snapshot width '+name)
            clears={r['CD'] for r in cells.values()}
            require(clears=={pipe+'_i[2]'} and {r['CK'] for r in cells.values()}=={clk},
                    'Local statistics release '+name)
            payload[name]=dict(bits=len(cells),clock=clk,async_clear=sorted(clears))
    return dict(response=response(vm,split),reset_release=reset,stats=payload)


def pll(mrp,clocking):
    info=mrp.split('PLL Instance Name:')[1:]
    apps=[p for p in info if p.strip().startswith('application/application_pll/')]
    require(len(apps)==1,'Application PLL count')
    app=apps[0]
    domains={}
    for key,terminal,net,expected in [('A','CLKOP',None,5),('B','CLKOS','apb_clk',23),('C','CLKOS2','axi_clk',17)]:
        for field,value in [('Divider',expected),('Post Divider Shift',expected),('Section VCO Phase Shift',0)]:
            actual=int(unique(r'^  '+key+' '+field+r':\s+(\d+)\s*$',app))
            require(actual==value,'Application PLL '+key+' '+field)
        pins=[(n,loads) for n,loads,p in clocking if p=='application.application_pll.lscc_pll_inst.gen_no_refclk_mon.u_PLL.PLL_inst/'+terminal]
        require(len(pins)==1 and int(pins[0][1])>0 and (net is None or pins[0][0]==net),
                'Application PLL '+terminal+' clock destination')
        domains[terminal]=dict(counter=expected,divide=expected+1,mhz=1500/(expected+1),net=pins[0][0])
    return domains


def mapping(folder,vm,mrp,clocking,split,near=False):
    data=topology(vm,split,near=near)
    if split:data['application_pll']=pll(mrp,clocking)
    return data


def sdc(rows,split):
    clean=[r.replace('{','').replace('}','') for r in rows]
    def match(value):require(clean.count(value)==1,'Missing or duplicated in STA '+value)
    for src,dst in RESET:
        match(f'set_false_path -from [get_pins {src}] -to [get_pins {dst}]')
    match(f'set_max_delay -from [get_pins {BOUND[0]}] -to [get_pins {BOUND[1]}] -datapath_only 5')
    require(len([r for r in rows if 'WDO' in r and r.endswith('-datapath_only 5')])==5,'AXI payload CDC limits')
    prefix=FIFO.replace('/','.')
    for side,ptr,limit in [('wr','wp',10.8),('rd','rp',6.75)]:
        found=[r for r in clean if prefix+side+'_encode_async.' in r]
        require(len(found)==1 and found[0].endswith('-datapath_only '+str(limit)),'B Gray CDC delay '+side)
        src,dst=found[0].split(' -to ')
        for bit in range(4):
            require(f'{prefix}{side}_encode_async.{side}_grey_sync_r[{bit}].ff_inst/Q0' in src and
                    f'{prefix}{ptr.upper()}_RA.{ptr}_sync1_r[{bit}].ff_inst/M0' in dst,
                    'B Gray constraint pin '+side+' '+str(bit))
    if split:
        match('create_generated_clock -name apb_clk -source [get_ports osc_125] -divide_by 2 [get_pins application/application_pll/lscc_pll_inst/gen_no_refclk_mon.u_PLL.PLL_inst/CLKOS]')
        match('set_clock_uncertainty 0.05 [get_clocks apb_clk]')
    return dict(reset_exception_count=12,axi_b_response_bound_ns=5,gray_wr_ns=10.8,gray_rd_ns=6.75,
                separate_apb=split)


def endpoints(section,stage,split,near=False):
    """Check the shift-register D inputs left timed, plus bidirectional Gray controls."""
    table=re.split(r'^\d+\.\d+\s+Endpoint slacks\s*$',section,flags=re.M)[1].split('Detailed Report')[0]
    engine='application/wide.fast.engine/'
    chains={'axi_rst_pipe':4,'sclk_rst_pipe':4,'seq_release':8,
            engine+'stats_source_rst_pipe':3,engine+'stats_sink_rst_pipe':3}
    if split:chains['apb_rst_pipe']=4
    if near:
        require(split,'APB head timing without PCLK')
        chains['apb_rst_head']=2
    expected={f'{name}_reg[{i}].ff_inst/DF' for name,size in chains.items() for i in range(1,size)}
    if near:
        # Audit related launch to the head, local recovery of all four tail
        # registers and APB release into every sequencer stage at all corners.
        for name in ('apb_rst_head','apb_rst_pipe','seq_release'):
            expected.update(f'{name}_reg[{i}].ff_inst/LSR' for i in range(chains[name]))
        expected.add('apb_complete_reg.ff_inst/LSR')
    for i in range(4):
        if stage!='hold_cold':expected.add(FIFO+f'genblk17.async.out_buffer[{i}].ff_inst/DF')
        for side in ('wp','rp'):
            for reg in ((2,) if stage=='hold_cold' else (1,2)):
                expected.add(FIFO+side.upper()+f'_RA.{side}_sync{reg}_r[{i}].ff_inst/DF')
    observed={}
    pending=[]
    for line in table.splitlines():
        if '/' in line:
            pending.extend(pin for pin in re.split(r'[\s{}]+',line.split('|',1)[0]) if pin in expected)
        end=re.search(r'\|\s*(-?[0-9.]+) ns\s*$',line)
        if end:
            for pin in pending:observed[pin]=min(observed.get(pin,999),float(end[1]))
            pending.clear()
    require(not expected-observed.keys(),'Missing release timing endpoints '+str(sorted(expected-observed.keys())))
    require(min(observed.values())>=0,'Negative release control or response timing')
    return dict(timed_pins=len(observed),worst_ns=min(observed.values()),slack_ns=observed)


def registers(log,bounded=False):
    """All four RAM bits and both directions of Gray synchronization stay visible."""
    prefix=FIFO.replace('/','.')
    actual=[tuple(r.split()) for r in log.splitlines() if r.startswith(prefix)]
    expected=[(prefix+f'mem_ram.dpram_inst_{i}',f'DI{j}','from','sclk_o','to','codec_clk')
              for i in range(2) for j in range(2)]
    if bounded:
        # With the explicit RAM→capture bound the reported boundary moves
        # from the RAM DI pins to the four output register M0 pins.
        expected=[(prefix+f'genblk17.async.out_buffer[{i}].ff_inst','M0','from','sclk_o','to','codec_clk')
                  for i in range(4)]
    for side,source,dest in [('wp','sclk_o','codec_clk'),('rp','codec_clk','sclk_o')]:
        expected.extend((prefix+side.upper()+f'_RA.{side}_sync1_r[{bit}].ff_inst','M0',
                         'from',source,'to',dest) for bit in range(4))
    require(sorted(actual)==sorted(expected),'B FIFO mapped CDC register inventory')
    return len(actual)
