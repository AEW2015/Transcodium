"""Self-contained interactive quality and tracking comparison."""
from pathlib import Path
import json,sys
D=Path(__file__).resolve().parents[1]/'results'
def collect(stem):
    values={}
    for tag,source in [('old','base_scenes'),('new',stem+'_scenes'),('rx',stem+'_receiver_clips')]:
        data=json.loads((D/(source+'.json')).read_text())
        for section in ('full','holdout'):
            for a in 'FH':
                matched=[r for r in data if r['arch']==a and r['scope'].split('_')[0]==section and r.get('process','filter')=='filter']
                assert [r['scene'] for r in matched]==[f'{i:02}' for i in range(1,17)]
                values[tag+a+section]=[[r['name'],*[r[k] for k in ('d50_vmaf','d50_neg','d50_ssim','tracking','object_recall','text_recall')]] for r in matched]
    return values
def render(stem,path):
    page=Path(__file__).with_name('radar.template.html').read_text()
    d=collect(stem)
    assert page.count('@@TABLE@@')==1
    path.write_text(page.replace('@@TABLE@@',json.dumps(d,separators=(',',':'),allow_nan=False).replace('<',r'\u003c')))
    print('PASS',len(d)*16,'clip views',path)
if __name__=='__main__':render('final',D/'radar.html')
