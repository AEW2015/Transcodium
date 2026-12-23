"""Regenerate CertusPro pilot IP from local Lattice packages, then preflight in a new build tree."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
# Radiant 2026.1.0.37.0. Pinned JSON, IP package metadata and stock reference PLL.
CONFIG = {'pcie_ep': '949dcd2072aae64bc98ca80ae0f2f891b98cf025563abb43957c963b5b9cd88b',
          'lpddr4_mc': '8fe6b78c8f76b9ab9a6adc82921e91156fa009fc14443f7b41f50441d6ed22f0'}
META = {'pcie_ep': '346cb235daaa3212412fdc5ab2fdc020d93b67de73b7eea972929a7a2a2e931e',
        'lpddr4_mc': 'c5223ea434ffa44b60af3380d4d0c458f977ff7e338bce8969d2f0565dc95086'}
IPK = {'pcie_ep':'a4e19f93a55a3e8c151fc811aeee21d3f43bd44d4c96e6e41790f5b044272ee9',
       'lpddr4_mc':'f31ca73f57d680f7acc73f1b219a08a7ee80cc95d10cbb5534781c81acf0479e'}

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def check(ok, message):
    if not ok:
        raise ValueError(str(message))

def generate(args, name, vendor):
    vendor=vendor.resolve(strict=True)
    if vendor.is_dir():
        return run_ipgen(args,name,vendor)
    # Unpack only the exact IPK used for this release, outside the Git tree
    # or in the ignored output directory. Remove the unpacked copy on exit.
    with vendor.open('rb') as stream, tempfile.TemporaryDirectory(dir=args.out) as work:
        check(sha(stream.read())==IPK[name],f'Unexpected IPK digest for {name}')
        stream.seek(0)
        with zipfile.ZipFile(stream) as pkg:
            pkg.extractall(work)
        return run_ipgen(args,name,Path(work))

def run_ipgen(args, name, vendor):
    cfg = HERE / (name + '.json')
    check(sha(cfg.read_bytes()) == CONFIG[name], cfg)
    vendor = vendor.resolve(strict=True)
    check(sha((vendor/'metadata.xml').read_bytes()) == META[name], vendor)
    output = args.out / name
    output.mkdir()
    root = '/opt/lattice/radiant/2026.1'
    if not args.docker:
        root = os.environ.get('RADIANT_ROOT',root)
    foundry = Path(root)/'ispfpga'
    cmd = []
    job = args.out
    if args.docker:
        cmd = ['docker','run','--rm','--pull','never','--network','none','--cap-drop','ALL',
               '--cpus','2','--memory','2g','--memory-swap','2g','--user',f'{os.getuid()}:{os.getgid()}',
               '--env','HOME=/tmp','--env',f'FOUNDRY={foundry}',
               '-v',f'{vendor}:/vendor:ro','-v',f'{HERE}:/config:ro','-v',f'{args.out}:/job',
               '-w','/job','--entrypoint',str(foundry/'bin/lin64/ipgen'),args.docker]
        vendor, cfg, job = Path('/vendor'), Path('/config')/cfg.name, Path('/job')
    else:
        cmd = [str(foundry/'bin/lin64/ipgen')]
    cmd += ['-o',str(job/name),'-proj_dir',str(job),'-ip',str(vendor),'-cfg',str(cfg),
            '-name',name,'-platform','Radiant','-a','LFCPNX','-f','LFCPNX','-p','LFCPNX-100',
            '-t','LFG672','-sp','9_High-Performance_1.0V','-op','Industrial']
    subprocess.run(cmd, env={**os.environ, 'FOUNDRY':str(foundry)}, cwd=args.out, check=True)
    return output

def patch(raw, edits):
    for old, new in edits:
        check(raw.count(old)==1, f'unexpected wrapper near {old!r}')
        raw = raw.replace(old,new)
    return raw

def pll(stock, design):
    check(sha(stock)=='aeac632295c63fceffaf29b5de5a1d74cfbc279fef0969f312a9a69f55f55cd2',
          'unexpected PCIe NON_DMA reference PLL')
    clock = patch(stock, [
        (b'        clkos_o, \n', b'        clkos_o, clkos2_o, \n'),
        (b'    output clkos_o ;', b'    output clkos_o, clkos2_o ;'),
        (b'.CLKOS2_EN(0)', b'.CLKOS2_EN(1)'),
        (b'.CLKOS2_FREQ_ACTUAL(100.0)', b'.CLKOS2_FREQ_ACTUAL(83.333333333)'),
        (b'.DIVOS2_ACTUAL_STR("7")', b'.DIVOS2_ACTUAL_STR("17")'),
        (b'.DELC("7")', b'.DELC("17")'),
        (b'.clkos2_o(),', b'.clkos2_o(clkos2_o),')])
    if design == 'H':
        clock = patch(clock, [
            (b'.CLKOS_FREQ_ACTUAL(125.0)', b'.CLKOS_FREQ_ACTUAL(62.5)'),
            (b'.DIVOS_ACTUAL_STR("11")', b'.DIVOS_ACTUAL_STR("23")'),
            (b'.DELB("11")', b'.DELB("23")')])
    return clock

def prepare(args):
    pcie = generate(args,'pcie_ep',args.pcie)
    ep = patch((pcie/'rtl/pcie_ep.sv').read_bytes(), [
        (b'.LINK0_ASPM_SUPPORT(0)',b'.LINK0_ASPM_SUPPORT("NO_ASPM")')])
    # Compare the public interface and parameters separately from encrypted vendor content.
    public, sep, _ = ep.partition(b'pragma protect')
    public = re.sub(rb'(?m)^ +\d{4} \d{2} \d{2} \d{2}:\d{2}:\d{2}$',b'',public)
    check(sep and sha(public)=='a45f75476ec8ca49e7317ae693bd99d42cb947d2fc0f24aa30f6b721a86f5be7',
          'PCIe wrapper parameters differ from the tested design')
    stock = (pcie/'testbench/NON_DMA/pll_250.sv').read_bytes()
    if args.lpddr4:
        mem = generate(args,'lpddr4_mc',args.lpddr4)
        cfg = json.loads((mem/'lpddr4_mc.cfg').read_text())
        check(dict(DDR_IF_TYPE='LPDDR4',DATA_INTERFACE='AXI4',**cfg)==
              json.loads((HERE/'lpddr4_mc.json').read_text()), 'unexpected LPDDR4 settings')
        check(sha(re.sub(rb'(?m)^ +\d{4} \d{2} \d{2} \d{2}:\d{2}:\d{2}$',b'',
                     (mem/'rtl/lpddr4_mc_bb.sv').read_bytes()))==
              'a7ac10c9bbe487eba8b7446fb233d78ec23efb2ef1af95b1d0076c55b002b9fb','LPDDR4 port mismatch')
    for a in args.designs:
        src = HERE.parent/'cad'/a/'radio'
        dest = args.out/a
        expected = json.loads((src/'candidate.json').read_text())['expected']
        (dest/'ip').mkdir(parents=True)
        for d in ('rtl','fpga'):
            shutil.copytree(src/d, dest/d, ignore=shutil.ignore_patterns(
                'pcie_ep.sv','pll_250.sv','lpddr4_mc.sv','build','ip','__pycache__'))
        (dest/'ip/pcie_ep.sv').write_bytes(ep)
        (dest/'ip/pll_250.sv').write_bytes(pll(stock,a))
        if a=='H':
            shutil.copyfile(mem/'rtl/lpddr4_mc.sv',dest/'rtl/lpddr4_mc.sv')
        for name in ('pcie_ep.sv','pll_250.sv','lpddr4_mc.sv'):
            if name.startswith('lpddr4') and a=='F':
                continue
            path = dest/('rtl' if name.startswith('lpddr4') else 'ip')/name
            matched = sha(path.read_bytes())==expected['inputs/'+name]
            check(matched or name!='pll_250.sv','PLL mismatch')
            print(a, name, 'same as measured input' if matched else 'regenerated vendor file, new digest')
        subprocess.run(['bash','fpga/build.sh','preflight','--ip-dir','ip'],cwd=dest,check=True)

if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pcie',type=Path,required=True,help='PCIe x4 v3.6.0 IPK or extracted directory')
    parser.add_argument('--lpddr4',type=Path,help='memory controller v2.5.0 IPK or extracted directory for H')
    parser.add_argument('--design',choices=('F','H','both'))
    parser.add_argument('--out',type=Path,required=True,help='fresh build directory')
    parser.add_argument('--docker',help='local Radiant 2026.1 image, otherwise use native ipgen')
    args=parser.parse_args()
    if args.design is None:
        args.design='both' if args.lpddr4 else 'F'
    args.designs='FH' if args.design=='both' else args.design
    if 'H' in args.designs and not args.lpddr4:
        parser.error('H requires --lpddr4 PACKAGE')
    if args.design=='F':
        args.lpddr4=None
    args.out=args.out.resolve()
    args.out.mkdir(parents=True,exist_ok=False,mode=0o700)
    prepare(args)

