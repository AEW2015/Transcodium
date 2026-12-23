"""Stage existing cycle-accurate requester testbench with the short geometry."""
from stage import *
import sys
import importlib.util
SOL='8b5cc89f6774d307ccf605bd8f72d1c4984b2a5aa3638e8a147c193f6210ea35'
def overlay(folder, mode):
    p=HERE.parent/'sol/stage.py'
    if digest(p.read_bytes()) != SOL: raise ValueError('Sol source hash mismatch')
    spec=importlib.util.spec_from_file_location('sol_pinned',p)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.stage(folder,mode)
    if digest(p.read_bytes()) != SOL: raise ValueError('Sol source changed')


OBS={
 'F': {'probe.sv':'97a58fd0a3085a2a75b1112d16af55a847b324bc3f94824eef5fc368539a7e1d',
       'requester.cpp':'ba482d7541047c06d7868f424317c0a897cce493d158beef44cfa22c2ca45d61'},
 'H': {'probe.sv':'a9077ce9d8b684b9b813da20e5ac2d82b3841e191791378f4a649de2eaa6befe',
       'requester.cpp':'eb2ed2de71457a640c11b83ee2d61d835c7389658d6f081f97792ee197424579',
       'port.hpp':'af234fc571fe6261ed3f690c7782bd190aa0c4367e8eeb4f21285af6c51df3b3'},
}
def copy_checked(src, dest, sha):
    data=src.read_bytes()
    if digest(data)!=sha:
        raise ValueError('unexpected source '+str(src))
    dest.write_bytes(data)

def prepare(folder,arch,before=False,mode=None):
    if arch not in BASE or folder.parent!=HERE or not folder.name.startswith('sim.'):
        raise ValueError('Expected private sim directory')
    original=MIX/arch/'mix/rtl'
    src=ROOT/arch/('verify' if arch=='F' else 'build/sim-dma/verify')
    expected=json.loads((original.parent/'candidate.json').read_text())['expected']
    manifest=(original/'sources.f').read_bytes()
    if digest(manifest)!=expected['inputs/sources.f']:
        raise ValueError('unexpected source manifest')
    names=manifest.decode().splitlines()[8:]
    names=[n for n in names if n not in ('lpddr4_mc.sv','lpddr4_apb_init_debug.sv')]
    for name in names+[DMA,'dma_bench.sv']:
        copy_checked(original/name,folder/name,expected['inputs/'+name])
    (folder/'rtl.f').write_text('\n'.join(names)+'\n')
    copy_checked(ROOT/'F/build/staged/rtl/pilot_scaler.sv', folder/'pilot_scaler.sv',
        'b7390ec0cb3c230d60d9f81bd0f881fc2ca617cfc96b09a0bb487aba3214e802')
    if not before: apply(folder,arch)
    if mode is not None: overlay(folder,mode)
    for name, sha in OBS[arch].items():
        copy_checked(src/name,folder/name,sha)
    if before: return
    cpp=folder/'requester.cpp'
    txt=edit(cpp.read_text(),'WORDS = 783360, RESULT = 131072;',f'WORDS = {WORDS}, RESULT = 131072;')
    txt=edit(txt, 'put(4, WORDS * 4);', 'put(4, getenv("OLD_SIZE") ? 3133440 : WORDS * 4);')
    cpp.write_text(txt)

if __name__=='__main__':
    tag=sys.argv[2]
    prepare(Path(sys.argv[1]).resolve(),tag[0],tag.endswith("_before"),int(tag.split("_p")[1]) if "_p" in tag else None)
