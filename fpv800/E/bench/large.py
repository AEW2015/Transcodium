"""Control and diagnostics for J, which accepts the third native profile."""
import sys,re,shutil
from pathlib import Path
from stage import ROOT,stage
a='J'
base=ROOT/a;verify=base/'verify'
shutil.copy2(ROOT/'E/verify/build/libcheck.so',verify/'build/libcheck.so')
for src in ['check_last.py','check_camera.py','camera_fixture.py']:
    text=(ROOT/'E/verify'/src).read_text().replace('lpc7e','lpc7j')
    text=re.sub(r'\bE\b','J',text)
    text=text.replace('((640,360),(854,480))','((640,360),(854,480),(960,540))').replace('profile=int(h==480)','profile=(360,480,540).index(h)')
    if src=='camera_fixture.py':text=text.replace('(360,480)','(360,480,540)')
    (verify/src).write_text(text)
(verify/'requester_capture.py').write_text('''import sys,subprocess,hashlib,json
from pathlib import Path
HERE=Path(__file__).resolve().parent
BUILD=HERE/'build'
sys.path.insert(0,str(HERE.parent))
SIM=BUILD/'obj/Vprobe'
def fixed_source():
    assert (HERE/'map_match.json').is_file()
    subprocess.run(['sha256sum','--check','--quiet',BUILD/'binary.sha256'],check=True,cwd=HERE)
''')
stage(a)
for p in (base/'build').glob('paired_*.py'):
    s=p.read_text().replace('D.fast.pack','E.fast.pack').replace('D/fast/','E/fast/')
    if p.name=='paired_capture.py':
        s=s[:s.index('    for idx in SCENES:')]+'''    assert not full
    for idx in SCENES:yield Trial('boardJ',idx,540)
    yield Trial('boardJ-live1','cam',540,30,960,True,False)

'''+s[s.index('def variants():'):]
        s=s.replace('assert len(run)==(16 if a.only_full else 86+16*a.full+128*a.variants)','assert len(run)==18 and not a.variants and not a.full')
    if p.name=='paired_test.py':
        s=s.replace('for h in (480,360):','for h in (480,360,540):')
    p.write_text(s)
s=(ROOT/'review/protocol.py').read_text().replace('HERE=Path(__file__).resolve().parent','HERE=Path(__file__).resolve().parents[2]/"review"')
s=s.replace('if meta["arch"]=="A" else','if meta["arch"] in ("A","E","F","G","H","J","K") else')
s=s.replace('        if "cycles" in row:', '''        if "sim_wall_s" in meta:
            dt=round(float(row["ready_ms"])*MS)
        elif "cycles" in row:''')
(ROOT/'E/bench/protocol.py').write_text(s)
