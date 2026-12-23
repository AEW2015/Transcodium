"""Install the read-only LPDDR4 telemetry helper after generating the live scripts."""
from pathlib import Path
import re
ROOT=Path(__file__).resolve().parents[2]
for a in 'GHK':
    p=ROOT/a/'build/paired_capture.py'
    s=p.read_text()
    if 'with reader.session()' in s:continue
    s=re.sub(r'from (E.adapter|J.ddr).telemetry import snapshot','from E.adapter import reader',s)
    s=s.replace('telemetry=snapshot(','telemetry=reader.snapshot(')
    s=s.replace('            for trial in run:execute(fd,trial,a.digest,prep)','            with reader.session():\n                for trial in run:execute(fd,trial,a.digest,prep)')
    assert 'with reader.session()' in s and 'reader.snapshot(' in s
    p.write_text(s)
    p=ROOT/a/'build/paired_test.py'
    s=p.read_text().replace("C/'verify/results.json')","C/'verify/results.json',C.parent/'E/adapter/reader.py',C.parent/'J/ddr/telemetry.py')")
    assert 'reader.py' in s
    p.write_text(s)
for a in 'GHK':
    p=ROOT/a/'build/paired_capture.py'
    s=p.read_text()
    if 'reader as ddr_reader' not in s:
        s=s.replace('from E.adapter import reader','from E.adapter import reader as ddr_reader').replace('reader.snapshot(','ddr_reader.snapshot(').replace('reader.session(','ddr_reader.session(')
        p.write_text(s)
    p=ROOT/a/'build/paired_test.py'
    s=p.read_text()
    if 'def fake_snapshot(' not in s:
        s=s.replace('        def stub(','''        checked=[]
        def fake_snapshot(fd,sub,previous):
            assert fd==9384
            fid=app.ddr_reader._completion(sub,previous)
            assert previous==(len(checked) or None)
            checked.append(fid)
            return dict(generation=len(checked))
        def stub(''').replace('assert fd==-1','assert fd==9384').replace("with patch.object(app,'E'","with patch.object(app.ddr_reader,'snapshot',fake_snapshot),patch.object(app,'E'").replace("app.execute(-1,t,'simulation',None)","app.execute(9384,t,'simulation',None)\n            assert len(checked)==len(SELECT)")
        p.write_text(s)
