"""Mandatory controller clock uncertainties and Synplify scalar APB pin."""
from pathlib import Path
VENDOR='*.src_to_dest_rstn*[*]*/DF'
SCALAR='*.src_to_dest_rstn.ff_inst/DF'


def vendor_clock_text(ip):
    # IPUG-02127-2.2 §7.2.2.2. Exclude example-design clock sources,
    # traffic generation logic and reset exceptions from the controller.
    pdc=(ip/'eval/constraint.pdc').read_text().splitlines()
    body='\n'.join(pdc[3:9])
    if (body.count('create_generated_clock ')!=3 or
        body.count('set_clock_uncertainty -setup')!=3 or
        body.count('*/lscc_lpddr4_mc_inst/')!=6):
        raise ValueError('unexpected clock constraint template')
    return body.replace('*/lscc_lpddr4_mc_inst/','u_lpddr4_mc/lscc_lpddr4_mc_inst/').replace(' }]','}]')


def adapt(pdc,ip,sub):
    # The destination of this 2 ns constraint is a scalar flop in the
    # direct industrial Synplify flow, despite the generated vector pattern.
    pdc=sub(pdc,VENDOR,SCALAR)
    # Connecting CLKOS2 to two consumers promotes the synthesized net to
    # top-level axi_clk. Use the PLL pin, independent of that net alias.
    pdc=sub(pdc,'[get_nets {application/clk_codec}]',
            '[get_pins {application/application_pll/lscc_pll_inst/gen_no_refclk_mon.u_PLL.PLL_inst/CLKOS2}]')
    # In shared-clock builds apb_complete and axi_apb_sync are synchronous.
    # Retain only the actual asynchronous status input exceptions.
    line='set_false_path -to [get_pins {axi_*_sync_reg[0].ff_inst/DF}]'
    pdc=sub(pdc,line,'\n'.join(line.replace('axi_*_',f'axi_{n}_') for n in ('init','ctrl_pll','trn_err')))
    pdc+='\n# LPDDR4 generated uncertainty per FPGA-IPUG-02127-2.2 section 7.2.2.2.\n'
    pdc+=vendor_clock_text(ip)+'\n'
    return pdc
