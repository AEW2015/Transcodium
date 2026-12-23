"""Verify the optional patch against six frozen map receipts without modifying them."""
from pathlib import Path
import json
import shutil
from tempfile import TemporaryDirectory
from stage import apply,ROOT,HERE,digest,NAME,BASE,CDC

EXPECTED={'internal':'6cc8acaa5989ef68ed75abe9d31ac8c0029d866b796c5f869dbc2eb424a2e7ed',
          'ddr':'2935af0efb23b58490e91c37a3229c7fb7a723ecd52e4c655ac8ac4b24a08823'}

def require(value,msg):
    if not value: raise ValueError(msg)

def verify(case,work):
    folder=ROOT/case/'build/map'
    kind='internal' if case in 'EFJ' else 'ddr'
    old=folder/'inputs'
    files={name.removeprefix('inputs/'):h for h,name in (row.split(maxsplit=1) for row in
           (folder/'inputs.sha256').read_text().splitlines()) if name.startswith('inputs/')}
    sw=work/case
    sw.mkdir()
    chosen={NAME,'result_cdc.sv','stream_cdc.sv','pilot_cdc.sv','dma_bench_wide.sv',
            'clocks.ldc','bridge.pdc','ingress_pair.sv'}
    for name in chosen:
        require(files[name]==digest((old/name).read_bytes()),f'{case} map source mismatch {name}')
        shutil.copyfile(old/name,sw/name)
    require(files[NAME]==BASE[kind] and files['result_cdc.sv']==CDC,'unexpected serializer input')
    require(apply(sw)==EXPECTED[kind],f'wrong staged digest {case}')
    changed=[n for n in chosen if (old/n).read_bytes()!=(sw/n).read_bytes()]
    require(changed==[NAME],f'unexpected changes {changed}')
    source=(old/NAME).read_bytes()
    new=(sw/NAME).read_bytes()
    require(new==(HERE/'variant'/kind/NAME).read_bytes(),'variant differs')
    # Descriptor ports, all CDCs, reset, pilot and error sync precede this marker.
    mark=b'    wire take = out_valid && out_ready;'
    require(source.split(mark)[0]==new.split(mark)[0],'changed control or CDC')
    require(source.split(b'endmodule',1)[1]==new.split(b'endmodule',1)[1],'changed upper queue')
    for corrupted in [NAME,'result_cdc.sv']:
        for name in [NAME,'result_cdc.sv']: shutil.copyfile(old/name,sw/name)
        with (sw/corrupted).open('ab') as f:f.write(b' ')
        try:apply(sw)
        except ValueError:pass
        else:raise RuntimeError(f'{corrupted} alteration accepted')
    return dict(baseline=files[NAME],candidate=EXPECTED[kind],unchanged={n:files[n] for n in sorted(chosen-{NAME})},
                mutation_rejections=2)

if __name__=='__main__':
    with TemporaryDirectory(dir=HERE/'build') as tmp:
        rows={n:verify(n,Path(tmp)) for n in 'EFGHJK'}
    (HERE/'checks.json').write_text(json.dumps(rows,indent=2)+'\n')
    print('PASS six frozen baselines, twelve negative cases')
