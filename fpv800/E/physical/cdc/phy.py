"""Count, classify, and verify every reported LPDDR4 interface coverage gap.

These are not timing constraints. A comparison never changes the vendor
timing results, measures PHY margin or establishes hardware correctness.
"""
from collections import Counter
from .stage import require,digest
import re

GUIDE='f7f519317129a72087831f0f581cbae8076a3d25a75719a2f897e747d1763d40'


def evidence(vm,inputs,ip,test):
    guideline=next((test/'vendor_docs/text').glob('FPGA-IPUG-02127-2.2*'))
    require(digest(guideline.read_bytes())==GUIDE,'Review changed IPUG evidence')
    compared={}
    for name in ('constraint.sdc','lpddr4_mc.ldc'):
        known=(test/'ip/lpddr4_mc/constraints'/name).read_bytes()
        actual=(ip/'constraints'/name).read_bytes()
        expected=known.replace(b'operation "Commercial"',b'operation "Industrial"').replace(
                               b'LFCPNX-100-9LFG672C',b'LFCPNX-100-9LFG672I')
        require(actual==expected,'Vendor tester mismatch '+name)
        compared[name]=dict(tester_sha256=digest(known),industrial_sha256=digest(actual))
    seq=(inputs/'lpddr4_apb_init_debug.sv').read_text()
    require(re.search(r"TRN_EN\s*=\s*32'h0000_00ff;",seq) and len(re.findall(r'apb_pwdata_o\s*<=\s*TRN_EN;',seq))==2,
            'Training operation must include write leveling')
    require(vm.count('.dqwl_i(dqwl_w[31:0])')==1,'Write-leveling tap')
    groups={}
    for cell,suffix,pins in (
        ('DELAYC','DQ_JD1.u_DQ_DLC',{'A':'dq_i_bb_w','Z':'dqwl_w'}),
        ('IDDRX4DQ','DQ_X4.u_DQ_IDDRX4DQ',{'D':'dqwl_w','DQSR90':'dqsr90_w'})):
        matches=re.findall('  '+cell+r' \\DQ\[(\d+)\]\.'+re.escape(suffix)+r' +\(\n([^;]+)\n\);',vm)
        require(len(matches)==32 and {int(i) for i,_ in matches}==set(range(32)),'PHY cell count '+cell)
        for i,body in matches:
            for p,signal in pins.items():
                lane=int(i)//8 if p=='DQSR90' else int(i)
                require(f'.{p}({signal}[{lane}])' in body,'PHY lane '+cell+' '+i)
        groups[cell]=len(matches)
    reset=(r'  LUT4 reset_n_i \(\s*\.A\(perst_n_c\),\s*\.B\(button_reset_n_c\),\s*'
           r'\.C\(pll_locked\),\s*\.D\(GND\),\s*\.Z\(reset_n_i_1z\)\s*\);\s*'
           r'defparam reset_n_i\.INIT="0x7F7F";')
    aliases=list(re.finditer(reset,vm))
    require(len(aliases)==1,'Check button/perst reset alias')
    # The TX rewrite moves the shared NAND into dma_bar. Resolve the path
    # from the mapped primitive before reading any uncovered endpoints.
    owner=vm[vm.rfind('module ',0,aliases[0].start()):aliases[0].start()].split()[1]
    require(owner in ('dma_bar','tlp_pack_x4'),'Unexpected reset primitive owner')
    name='control' if owner=='dma_bar' else r'\wide.tx_adapter'
    inst=re.findall(r'  '+owner+' '+re.escape(name)+r'\s+\(([^;]+)\);',vm)
    require(len(inst)==1 and all('.'+p+'('+net+')' in inst[0] for p,net in
         [('reset_n_i_1z','reset_n_i'),('perst_n_c','perst_n_c'),
          ('button_reset_n_c','button_reset_n_c'),('pll_locked','pll_locked')]),
          'Check reset LUT connectivity')
    reset_path='application/'+name.lstrip('\\')+'/reset_n_i'
    return dict(guide_sha256=GUIDE,guide_sections=['7.2.2','2.4.1.2'],training_enables='0xff',
                primitive_counts=groups,controller_dqwl_bits=32,tester_constraints=compared,reset_path=reset_path,
                limits='No historical tester timing database available. Input constraints and topology compared only.')


def expected():
    """Construct the exact set from the x32 physical interface, preserving duplicates."""
    paths=[]
    classes=Counter()
    def add(group,net,pin):
        classes[group]+=1
        paths.append('Net '+net+' *term* '+pin+' not covered')
    def port(name):
        add('external_port',name,name)
    top='u_lpddr4_mc/lscc_lpddr4_mc_inst/'
    command=top+'u_lp4mem/CA_GRP_ENA.u_ca_grp/'
    data=top+'u_lp4mem/u_dq_dqs_dm/'
    net=lambda path:path.replace('/','.')
    port('ddr_reset_n_o')
    add('reset_pad','ddr_reset_n_o_c','ddr_reset_n_o_pad.bb_inst/I')
    for kind,num in [('CK',1),('CKE',1),('CS',1),('CA',6)]:
        stem='CK_t' if kind=='CK' else kind
        for i in range(num):
            port('ddr_'+kind.lower()+f'_o[{i}]')
            bb=command+f'{kind}[{i}].u_{stem}_BB/'
            ena='ck' if kind in ('CK','CKE') else 'ca'
            add('command_enable',net(top)+ena+'_oe_n_w',bb+'T')
            for _ in range(1 if kind=='CK' else 2):
                add('command_data',net(command)+stem.lower()+f'_o_w[{i}]',bb+'I')
    for kind,num in [('DQS',4),('DMI',4),('DQ',32)]:
        k=kind.lower()
        for i in range(num):
            port(f'ddr_{k}_io[{i}]')
            stem='DQS' if kind=='DQS' else 'DQ'
            bb=data+f'{kind}[{i}].u_{stem}_BB/'
            output=k if kind=='DQS' else k+'_o'
            add('data_pad',net(data)+output+f'_odla_w[{i}]',bb+'I')
            add('data_pad',net(data)+k+f'_ts_odla_w[{i}]',bb+'T')
            if kind=='DQS':
                add('strobe_input',net(data)+f'dqs_bb_o_w[{i}]',data+f'DQSBUF[{i}].VREF.u0_DQSBUF.DQSBUFA_inst/DQSI')
            if kind=='DQ':
                add('data_delay',net(data)+f'dq_i_bb_w[{i}]',data+f'DQ[{i}].DQ_JD1.u_DQ_DLC/A')
                add('strobe_phase',net(data)+f'dqsr90_w[{i//8}]',data+f'DQ[{i}].DQ_X4.u_DQ_IDDRX4DQ/DQSR90')
                # Exact endpoints of this revision only. Reject changed security labels.
                sink=top+'u_ctrl_wrap/u_controller/secured_instance_195_5/secured_instance_174_9/'
                add('write_leveling_feedback',net(top)+f'dqwl_w[{i}]',sink+f'secured_instance_161_{710+i}/DF')
    require(len(paths)==257,'Unexpected x32 coverage inventory')
    return Counter(paths),dict(classes)


def compare(baseline,actual,reset_path='application/wide.tx_adapter/reset_n_i'):
    external,classes=expected()
    reference=baseline+external
    # Reset LUT name changed during logic merging. Pin assignments, truth
    # table and PLL-lock input verified independently by evidence().
    previous='application/application_pll/lscc_pll_inst/gen_no_refclk_mon.u_PLL_RNIF699B'
    current=reset_path
    for net,pin in [('perst_n_c','A'),('button_reset_n_c','B')]:
        key='Net '+net+' *term* '+previous+'/'+pin+' not covered'
        require(reference[key]==1,'Missing reset control baseline')
        del reference[key]
        reference[key.replace(previous,current)]+=1
    return dict(classes=classes,expected_ddr_terms=sum(classes.values()),
                added=list((actual-reference).elements()),missing=list((reference-actual).elements()),
                limits='DDR I/O and write-leveling feedback lack numerical STA coverage. Requires actual training and data checks.')
