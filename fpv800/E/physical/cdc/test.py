#!/usr/bin/env python3
"""Offline regressions for generated and routed artifacts, no board or licenses."""
from pathlib import Path
from collections import Counter
import json
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from report import ROOT,IP,TEST,DB,physical_terms,normalized,sections,mapping,timing,connections
from cdc import check,phy
from cdc.stage import validate,digest,RESET,BOUND
from cdc.apb import clkos


class CrossingChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base=ROOT/'K/build/map3'
        cls.vm=(cls.base/DB.parent/'dual_impl.vm').read_text()
        cls.route=ROOT/'G/build/route7'
        cls.apb=ROOT/'K/build/map4'

    def test_source(self):
        self.assertEqual(validate(self.base/'inputs')['updated'],check.RELEASE)
        self.assertEqual(check.inputs(self.apb/'inputs'),check.APB)
        self.assertEqual(clkos((self.base/'inputs/pll_250.sv').read_text()),(self.apb/'inputs/pll_250.sv').read_text())
        self.assertEqual(len(set(RESET)),12)
        self.assertFalse(any('*' in i for pair in RESET for i in pair))

    def test_release(self):
        cfg=check.topology(self.vm,False)
        self.assertEqual(cfg['stats']['ddr_sent']['bits'],256)
        altered=self.vm.replace('.D(seq_release[2])','.D(seq_release[1])')
        with self.assertRaisesRegex(ValueError,'Release topology'):
            check.topology(altered,False)

    def test_stats(self):
        altered=self.vm.replace('.CD(stats_sink_rst_pipe_i[2])','.CD(stats_reset_n_i)',1)
        with self.assertRaisesRegex(ValueError,'Local statistics release'):
            check.topology(altered,False)

    def test_payload(self):
        offset=self.vm.index('.DI(wr_rsp_id[3:0])')
        altered=self.vm[:offset]+self.vm[offset:].replace('.WCK(sclk_o)','.WCK(pclk_i)',1)
        with self.assertRaisesRegex(ValueError,'B payload'):
            check.response(altered,False)

    def test_coverage(self):
        baseline=Counter(physical_terms(json.loads((ROOT/'review/control.json').read_text())['uncovered_connections']))
        terms=[normalized(r) for r in (self.route/'uncoveredConn.log').read_text().splitlines() if r.strip()]
        actual=Counter(physical_terms(terms))
        result=phy.compare(baseline,actual)
        self.assertEqual((result['added'],result['missing']),([],[]))
        self.assertEqual(result['expected_ddr_terms'],257)
        altered=next(r for r in actual if '.dqwl_w[1]' in r)
        actual[altered]-=1
        actual[altered.replace('dqwl_w[1]','dqwl_w[2]')]+=1
        result=phy.compare(baseline,actual)
        self.assertEqual(len(result['added']),1)
        self.assertEqual(result['missing'],[altered])

    def test_vendor(self):
        phy.evidence(self.vm,self.base/'inputs',IP,TEST)
        altered=self.vm.replace('.Z(dqwl_w[3])','.Z(dqwl_w[4])')
        with self.assertRaisesRegex(ValueError,'PHY lane'):
            phy.evidence(altered,self.base/'inputs',IP,TEST)

    def test_shared_reset_owner(self):
        control=Counter(physical_terms(json.loads((ROOT/'review/control.json').read_text())['uncovered_connections']))
        self.assertEqual(phy.evidence(self.vm,self.base/'inputs',IP,TEST)['reset_path'],
                         'application/wide.tx_adapter/reset_n_i')
        for arch in 'HK':
            base=ROOT/arch/'build/map6'
            vm=(base/DB.parent/'dual_impl.vm').read_text()
            wires=(base.parent/'route63/uncoveredConn.log').read_text().splitlines()
            terms=Counter(physical_terms([normalized(r) for r in wires if r.strip()]))
            owner=phy.evidence(vm,base/'inputs',IP,TEST)['reset_path']
            self.assertEqual(owner,'application/control/reset_n_i')
            report=phy.compare(control,terms,owner)
            self.assertFalse(report['added'] or report['missing'])
            self.assertEqual(len(phy.compare(control,terms)['added']),2)
            for old,new in [('.reset_n_i_1z(reset_n_i)', '.reset_n_i_1z(GND)'),
                            ('defparam reset_n_i.INIT="0x7F7F"', 'defparam reset_n_i.INIT="0xFFFF"'),
                            ('  dma_bar control (', '  dma_bar altered (')]:
                self.assertEqual(vm.count(old),1)
                with self.assertRaisesRegex(ValueError,'reset'):
                    phy.evidence(vm.replace(old,new),base/'inputs',IP,TEST)

    def test_registers(self):
        log=(self.route/'cdcRegisters.log').read_text()
        self.assertEqual(check.registers(log),12)
        with self.assertRaisesRegex(ValueError,'CDC register inventory'):
            check.registers(log.replace('u_resp_fifo.u_fifo_dc.mem_ram.dpram_inst_0',
                                        'u_resp_fifo.u_fifo_dc.mem_ram.dpram_inst_1'))

    def test_apb_map(self):
        evidence={}
        issues=[]
        mapping(self.apb,evidence,issues)
        self.assertEqual(issues,[])
        clocks=evidence['release_crossings']['application_pll']
        self.assertEqual([clocks[k]['divide'] for k in ('CLKOP','CLKOS','CLKOS2')],[6,24,18])
        self.assertEqual(clocks['CLKOS']['net'],'apb_clk')

    def test_actual_estimate(self):
        # This diagnostic estimate really failed setup. Its APB and timing
        # attributes must still pass review and must never mask the failures.
        folder=self.apb.parent/'map4-estimate'
        evidence={}
        issues=[]
        timing((folder/'estimate.twr').read_text(),evidence,issues,True,True,True)
        conns=connections(folder,evidence['coverage_pct'],issues,True)
        self.assertEqual(issues,['Timing failed for setup_hot','Timing failed for setup_cold'])
        self.assertEqual(conns['release_inventory']['response_cdc_pins'],12)
        self.assertEqual(evidence['mpw_errors'],[])
        self.assertEqual([v['release']['timed_pins'] for v in evidence['corners'].values()],[40,40,28])

    def test_command_validation(self):
        # Mutation fixtures use a real pre-change TWR and constructed commands.
        # This is parser testing only, not a claim of measured timing.
        rows,_=sections((self.route/'routed.twr').read_text())
        with self.assertRaisesRegex(ValueError,'Missing or duplicated'):
            check.sdc(rows,False)
        rows.extend(f'set_false_path -from [get_pins {src}] -to [get_pins {dst}]' for src,dst in RESET)
        rows.append(f'set_max_delay -from [get_pins {BOUND[0]}] -to [get_pins {BOUND[1]}] -datapath_only 5')
        check.sdc(rows,False)
        with self.assertRaisesRegex(ValueError,'Missing or duplicated'):
            check.sdc(rows+[rows[-1]],False)
        rows[-1]=rows[-1].replace('only 5','only 8')
        with self.assertRaisesRegex(ValueError,'Missing or duplicated'):
            check.sdc(rows,False)


if __name__=='__main__':
    unittest.main()
