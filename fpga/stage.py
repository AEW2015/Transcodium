"""Reconstruct the Guard mapping inputs from independently supplied local IP."""
import argparse,hashlib,shutil
from pathlib import Path
here=Path(__file__).resolve().parent
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--ip',type=Path,help='directory containing matching pcie_ep.sv and pll_250.sv')
parser.add_argument('--output',type=Path,help='fresh build directory, omit for verification only')
a=parser.parse_args()
paths={}
for line in (here/'hashes').read_text().splitlines():
    digest,name=line.split()
    if name!=Path(name).name or name in paths:raise ValueError(name)
    directory=here/'inputs'
    if name in {'pcie_ep.sv','pll_250.sv'}:
        if not a.ip:
            if a.output:parser.error('--ip required for staging')
            continue
        directory=a.ip
    path=directory/name
    if path.is_file():
        contents=path.read_bytes()
    else:
        choices=[here.parent/'rtl'/profile/name for profile in ('common','guard')]
        source,=[q for q in choices if q.is_file()]
        contents=(here/'defines.svh').read_bytes()+source.read_bytes()
    if hashlib.sha256(contents).hexdigest()!=digest:raise ValueError(name+' does not match the Guard build')
    paths[name]=contents
print(len(paths),'verified Guard inputs')
if a.output:
    a.output.mkdir(parents=True,exist_ok=False)
    (a.output/'inputs').mkdir()
    for name,data in paths.items():(a.output/'inputs'/name).write_bytes(data)
    shutil.copyfile(here/'map.tcl',a.output/'map.tcl')
