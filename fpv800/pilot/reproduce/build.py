"""Rebuild the CertusPro-NX 480p30 releases without programming the board."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from inputs import DATA, PILOT, SEEDS, check, freeze, golden, sha, stage_inputs

HERE=Path(__file__).resolve().parent
ROOT=PILOT.parents[1]
IMAGE='sha256:dba56fd9a0fa798e57c377d834cf0a76d7d35df59df77102e5b7cf5330597816'
DB=Path('certuspro-nx/impl/dual_impl_map.udb')

def note(*args):
    print(datetime.datetime.now().astimezone().isoformat(timespec='seconds'),*args,flush=True)

def run(cmd,cwd,logfile):
    with logfile.open('w') as f:
        p=subprocess.run(cmd,cwd=cwd,stdout=f,stderr=subprocess.STDOUT)
    if p.returncode:
        tail=logfile.read_text(errors='replace').splitlines()[-14:]
        raise RuntimeError(f'{cmd[0]} failed, see {logfile}\n'+'\n'.join(tail))

def options():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',nargs='?',default='build',choices=(
        'build','preflight','map','route','host','restore','freeze','verify'))
    parser.add_argument('--design',choices=('F','H','both'),default='both')
    parser.add_argument('--out',type=Path,help='fresh output directory, existing for route/verify')
    parser.add_argument('--generate',action='store_true',help='regenerate IP from local Lattice packages')
    parser.add_argument('--pcie',type=Path,default=os.environ.get('FPV800_PCIE'))
    parser.add_argument('--lpddr4',type=Path,default=os.environ.get('FPV800_LPDDR4'))
    parser.add_argument('--image',default=os.environ.get('FPV800_IMAGE','lattice-radiant-2026.1:latest'))
    parser.add_argument('--license-file',type=Path,default=os.environ.get('FPV800_LICENSE',Path.home()/'lattice/lic.dat'))
    parser.add_argument('--jobs',choices=(1,2),type=int,default=2)
    parser.add_argument('--skip-host',action='store_true',help='build only FPGA images')
    opt=parser.parse_args()
    opt.designs='FH' if opt.design=='both' else opt.design
    if opt.action in ('route','verify') and not opt.out:
        parser.error('route and verify require --out pointing to a previous build')
    if opt.generate and opt.action in ('preflight','map','build'):
        if not opt.pcie or ('H' in opt.designs and not opt.lpddr4):
            parser.error('--generate needs --pcie PACKAGE and, for H, --lpddr4 PACKAGE')
    opt.license_file=opt.license_file.expanduser().resolve()
    return opt

def verify(opts,a,step):
    cmd=[sys.executable,'-B',HERE/'verify.py',a,opts.out/a/'map']
    if step!='map':
        cmd.append(opts.out/a/'route')
    if step=='final':
        cmd.append('--final')
    if opts.generate:
        cmd.append('--regenerated')
    run(cmd,opts.out,opts.out/a/(step+'-audit.json'))

def synthesis(opts,a):
    folder=opts.out/a
    folder.mkdir()
    stage=opts.out/'inputs'/a
    note(a,'synthesis and mapping')
    args=['bash','fpga/build.sh','map','--ip-dir','ip','--out',folder/'map',
          '--docker',opts.image,'--license-file',opts.license_file]
    run(args,stage,folder/'synthesis.log')
    actual={line.split(None,1)[1]:line.split(None,1)[0]
            for line in (folder/'map/inputs.sha256').read_text().splitlines()}
    check(actual==json.loads((stage/'staged.json').read_text()),'map inputs differ from staged set')
    note(a,'map completed',sha(folder/'map'/DB))
    verify(opts,a,'map')

def main():
    opts=options()
    if opts.action=='freeze':
        return freeze()
    if opts.out is None:
        (ROOT/'build').mkdir(exist_ok=True)
        opts.out=Path(tempfile.mkdtemp(prefix='fpv800.',dir=ROOT/'build'))
    else:
        opts.out=opts.out.resolve()
        if opts.action not in ('route','verify'):
            opts.out.mkdir(parents=True,exist_ok=False)
    note('Output',opts.out)
    if opts.action=='restore':
        for a in opts.designs:
            bit=DATA/a/'tested.bit'
            check(sha(bit)==golden(a),f'Original image mismatch {a}')
            (opts.out/a).mkdir()
            shutil.copyfile(bit,opts.out/a/'tested.bit')
            check(sha(opts.out/a/'tested.bit')==golden(a),a)
            note(a,'archived original restored, no synthesis',golden(a))
        return
    if opts.action in ('build','map','route') or opts.generate and opts.action=='preflight':
        image_id=subprocess.check_output(['docker','image','inspect','--format','{{.Id}}',opts.image],text=True).strip()
        check(image_id==IMAGE,'This release requires the recorded Radiant Docker image '+IMAGE)
        opts.image=image_id
    if opts.action in ('build','map','route'):
        check(opts.license_file.is_file(),f'Missing local Radiant license file {opts.license_file}')
    if opts.action in ('build','map','preflight'):
        stage_inputs(opts)
        (opts.out/'run.json').write_text(json.dumps(dict(designs=opts.designs,regenerated=opts.generate,
            image=opts.image,seeds=SEEDS),indent=2)+'\n')
        if opts.action=='preflight':
            return
    if opts.action in ('verify','route'):
        stored=json.loads((opts.out/'run.json').read_text())
        opts.generate=stored['regenerated']
    if opts.action=='host' or (opts.action=='build' and not opts.skip_host):
        note('Building host components without installing a driver')
        run(['bash',PILOT/'host/build.sh',opts.out/'host'],ROOT,opts.out/'host.log')
        if opts.action=='host':
            return
    with ThreadPoolExecutor(max_workers=opts.jobs) as pool:
        tasks=[pool.submit(build_one,opts,a) for a in opts.designs]
        for task in tasks:
            task.result()

def build_one(opts,a):
    if opts.action in ('map','build'):
        synthesis(opts,a)
    if opts.action=='route':
        verify(opts,a,'map')
    if opts.action in ('build','route'):
        from route import route
        route(opts,a,DB,run,verify,note)
    if opts.action=='verify':
        verify(opts,a,'final')
    if opts.action in ('build','route','verify'):
        from release import compare
        compare(opts.out/a,a)
    note(a,opts.action,'passed')

if __name__=='__main__':
    main()

