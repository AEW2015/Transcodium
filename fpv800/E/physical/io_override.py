#!/usr/bin/env python3
"""Restate *all* configured vendor I/O attributes in a private strict PDC.

Apply once after physical/stage.py --shared-clock --strict-pdc and before
the source snapshot is hashed. Never edit an existing mapping or route.
"""
from pathlib import Path
import argparse,json
from stage import HERE,IP,digest,require,sub

BASE='ec198804a111774e30df1e15bceb9ae0817b89efcb05173ad7930831afade186'


def transform(body):
    cfg=json.loads((IP/'lpddr4_mc.cfg').read_text())
    for name,expected in [('MC_CA_DRV',8),('MC_DQ_DRV',8),('MC_ODT_VAL',60),('DQ_SLEW_RATE','FAST'),
                          ('DQS_SLEW_RATE','FAST'),('CK_SLEW_RATE','FAST'),('CA_SLEW_RATE','MED')]:
        require(cfg[name]==expected,'wrong configuration '+name)
    # The tester restates IO_TYPE in PDC after the generated LDC. With
    # direct map this resets the omitted settings to 10mA / MED / OFF.
    for kind,count in (('LVSTL_I',2),('LVSTLD_I',1)):
        original='-iobuf {IO_TYPE='+kind+'} [get_ports $port]'
        replacement='-iobuf {IO_TYPE='+kind+' DRIVE=8 SLEWRATE=FAST TERMINATION=60} [get_ports $port]'
        require(body.count(original)==count,'unexpected number of '+kind+' data declarations')
        body=body.replace(original,replacement)
    # IP-generated CK and CS both use CK_SLEW_RATE. Keep CKE/CA at MED.
    for port in ('ddr_ck_o[0]','ddr_cs_o[0]'):
        expr='SLEWRATE=MED} [get_ports {'+port+'}]'
        body=sub(body,expr,expr.replace('=MED','=FAST'))
    return body


def apply(folder):
    folder=Path(folder).resolve()
    require(folder.name=='rtl' and folder.parent.name=='staged','expected a private staged/rtl')
    path=folder/'bridge.pdc'
    require(not path.is_symlink() and digest(path)==BASE,'expecting the reviewed shared-clock strict PDC')
    manifest=folder.parent/'physical.json'
    report=json.loads(manifest.read_text())
    require(report['staged']['bridge.pdc']==BASE,'unexpected physical.json')
    data=transform(path.read_text())
    path.write_text(data)
    report['staged']['bridge.pdc']=digest(path)
    report['sources'][str(HERE/'io_override.py')]=digest(HERE/'io_override.py')
    report['pdc_io_mode']='DQ/DMI/DQS 8 FAST 60, CK/CS 8 FAST, CA/CKE 8 MED'
    manifest.write_text(json.dumps(report,indent=2)+'\n')
    return report['staged']['bridge.pdc']


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('rtl',type=Path)
    print(apply(ap.parse_args().rtl))
