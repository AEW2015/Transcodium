"""Optionally extend J/K SRAM runs through all complete native 540p files and the K 480p control."""
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
for arch,count,sizes in [('J',18,(540,)),('K',90,(480,540))]:
    p=ROOT/arch/'build/paired_capture.py'
    s=p.read_text()
    if 'if t.height==540' in s:continue
    assert s.count('    assert not full')==1
    s=s.replace('    assert not full\n','').replace('def variants():',f"""    if full:
        for h in {sizes}:
            for row in SUITE:
                yield Trial('board{arch}-full',row['id'],h,30,int(row['frames']))

def variants():""")
    s=s.replace("    with (ROOT/'C/results/inputs.csv').open() as f:", """    inputs='E/results/inputs540.csv' if t.height==540 else 'C/results/inputs.csv'
    with (ROOT/inputs).open() as f:""")
    s=s.replace('if a.only_full:run=run[-len(SUITE):]',f'if a.only_full:run=run[-{len(sizes)}*len(SUITE):]')
    s=s.replace(f'assert len(run)=={count} and not a.variants and not a.full',f'assert len(run)==({len(sizes)*16} if a.only_full else {count}+{len(sizes)*16}*a.full) and not a.variants')
    s=s.replace("help='Add all 14,850 full-length replay pictures'","help='Include full non-looping videos at the finalist resolutions'")
    s=s.replace('assert native==convert(frame,w,h)','assert bytes(native)==bytes(convert(frame,w,h))')
    p.write_text(s)
