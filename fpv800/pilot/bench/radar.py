"""Render the self-contained 16-spoke F and H receiver comparison.

Run after receiver_report.py control and final. The display branches supply
quality, detection and text. Tracking always uses the independent tracking
queue. Only the two adaptive series use motion-assisted tracking.
"""
import argparse
from html import escape
import json
from pathlib import Path

D = Path(__file__).resolve().parents[1]/'results'
SCENES = [f'{i:02}' for i in range(1,17)]
CASES = [('old','control','current','plain'),
         ('new','final','current','plain'),
         ('rx','final','filter','motion')]

def indexed(rows, arch, scope, method=None):
    group = [r for r in rows if r['arch']==arch and r['scope']==scope+'_clip'
             and r.get('process')==method]
    assert sorted(r['scene'] for r in group)==SCENES, (arch,scope,method)
    return {r['scene']:r for r in group}

def collect(directory=D):
    values = {}
    conditions = {}
    files = {(run,kind):json.loads((directory/f'{run}_{kind}_clips.json').read_text())
             for run in ('control','final') for kind in ('receiver','tracking')}
    for tag,run,display,mode in CASES:
        for section in ('full','holdout'):
            for arch in 'FH':
                rows = indexed(files[run,'receiver'],arch,section,display)
                branch = indexed(files[run,'receiver'],arch,section,'track')
                motion = indexed(files[run,'tracking'],arch,section)
                series = []
                for scene in SCENES:
                    r, t, m = rows[scene], branch[scene], motion[scene]
                    assert r['name']==t['name']==m['name']
                    assert r['frames']==t['frames'] and t['track_match']==m['plain']
                    assert t['track_ref']==m['track_ref'] and t['track_found']==m['found']
                    assert 0<=m['plain']<=m['found']<=m['track_ref']
                    assert 0<=m['motion']<=m['found']
                    ref = (r['name'],r['frames'],m['track_ref'],r['object_ref'],r['word_ref'])
                    assert conditions.setdefault((section,scene),ref)==ref
                    retention = m[mode]/m['track_ref'] if m['track_ref'] else None
                    scores = [r['d50_vmaf'],r['d50_neg'],r['d50_ssim'],retention,
                              r['object_recall'],r['text_recall']]
                    for i,score in enumerate(scores):
                        if i>=3:
                            assert (score is None)==(ref[i-1]==0)
                        if score is not None:
                            assert 0<=score<=(100 if i<2 else 1)
                    series.append([escape(r['name']), *scores])
                values[tag+arch+section] = series
    return values

def render(directory=D):
    assert __debug__
    page = Path(__file__).with_name('radar.template.html').read_text()
    values = collect(directory)
    assert len(values)==12 and page.count('@@TABLE@@')==1
    payload = json.dumps(values,separators=(',',':'),allow_nan=False).replace('<',r'\u003c')
    path = directory/'radar.html'
    path.write_text(page.replace('@@TABLE@@',payload))
    print('PASS 6 series × 2 segments × 16 clips',path)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--results',type=Path,default=D)
    render(p.parse_args().results)
