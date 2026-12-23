#!/usr/bin/env python3
"""Offline regressions using immutable map inputs. No Radiant or board."""
import unittest
import tempfile
from pathlib import Path
from audit import inspect
from stage import ROOT,HERE,IP,sub,digest
import report,strict,io_override,pads

G=ROOT/'G/build/map2'
H=ROOT/'H/build/map'
K=ROOT/'K/build/map'


class PhysicalReview(unittest.TestCase):
    def test_both_masters(self):
        for folder,master in [(G,'last_axi'),(H,'motion_axi')]:
            cfg=inspect(folder/'inputs')
            self.assertEqual(cfg['axi_modules'][-1],master)
            self.assertEqual(cfg['physical_inputs'],report.REVIEWED)
            self.assertTrue(cfg['strict_pdc'] and cfg['shared_clock'])
            self.assertEqual(len(cfg['ddr_pins']),51)
            self.assertEqual(cfg['axi_signals'],31)

    def test_k_override(self):
        cfg=inspect(K/'inputs')
        self.assertTrue(cfg['complete_pdc_io'])
        self.assertEqual(cfg['explicit_60ohm_data_ports'],40)
        self.assertEqual(cfg['requested_attribute_overrides'],[])
        self.assertEqual(cfg['physical_inputs']['bridge.pdc'],report.FULL_IO)
        old=(G/'inputs/bridge.pdc').read_text()
        new=(K/'inputs/bridge.pdc').read_text()
        self.assertEqual(io_override.transform(old),new)
        self.assertEqual(len(old.splitlines()),len(new.splitlines()))
        self.assertEqual(sum(a!=b for a,b in zip(old.splitlines(),new.splitlines())),5)

    def test_detect_incomplete_data_pads(self):
        for folder in (G,H):
            issues=[]
            result=pads.verify(folder.parent/'route7/routed.pad',issues)
            self.assertEqual(len(result['pairs']),6)
            self.assertEqual(result['pcie_ports'],26)
            self.assertEqual(issues,['40 DDR data pads have 10mA/MED/OFF, expected 8mA/FAST/60 ohm'])

    def test_corrected_pdc(self):
        old=(G.parent/'map1/inputs/bridge.pdc').read_text()
        current=(G/'inputs/bridge.pdc').read_text()
        self.assertEqual(strict.adapt(old,IP,sub),current)

    def test_predecessors_rejected(self):
        for folder,reason in [('map','Oscillator: 2 of 1'),('map1','Map criticals: 2')]:
            data={}
            issues=[]
            report.mapping(G.parent/folder,data,issues)
            self.assertIn(reason,issues)
            self.assertFalse(data['inputs']['strict_pdc'])

    def test_removed_unused_port(self):
        data={}
        issues=[]
        report.mapping(G,data,issues)
        self.assertEqual(issues,[])
        self.assertEqual(data['dropped'],[0,2])
        self.assertIsNotNone(data['unused_controller_clock'])
        log=(G/'build.log').read_text()
        wrong=log.replace('Dropped constraints are:\n','Dropped constraints are:\nset_max_delay 40\n')
        self.assertNotEqual(log,wrong)
        self.assertIsNone(report.only_unused_clkop(G,data['diagnostics'],data['dropped'],wrong))
        self.assertIsNone(report.only_unused_clkop(G,data['diagnostics'],[0,3],log))
        loaded=log+'\n'+data['unused_controller_clock']['port'].replace('/','.').replace('.CLKOP','/CLKOP)')
        self.assertIsNone(report.only_unused_clkop(G,data['diagnostics'],data['dropped'],loaded))

    def mutate(self,name,before,after,expected):
        with tempfile.TemporaryDirectory(dir=HERE/'build') as work:
            work=Path(work)
            (work/'inputs').mkdir()
            target='inputs/'+name
            manifest=[]
            for raw in (G/'inputs.sha256').read_text().splitlines():
                _,path=raw.split()
                dest=work/path
                if path==target:
                    dest.write_text(sub((G/path).read_text(),before,after))
                else:dest.symlink_to(G/path)
                manifest.append(digest(dest)+'  '+path)
            (work/'inputs.sha256').write_text('\n'.join(manifest)+'\n')
            with self.assertRaisesRegex(ValueError,expected):
                inspect(work/'inputs')

    def test_bad_pad(self):
        self.mutate('bridge.pdc','{AB19}','{AB18}','ddr_100mhz_i')

    def test_bad_width(self):
        self.mutate('last_axi.sv','[255:0] axi_wdata,','[127:0] axi_wdata,','AXI direction/width')

    def test_cdc_limit(self):
        self.mutate('bridge.pdc',' 11.850',' 18.850','CDC codec_clk to dma_clk')

    def test_async_apb_clock(self):
        self.mutate('board_top.sv','.pclk_i(axi_clk)','.pclk_i(controller_sclk)','pclk_i')


if __name__=='__main__':
    (HERE/'build').mkdir(exist_ok=True)
    unittest.main()
