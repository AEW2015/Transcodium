"""Create a local interactive comparison using the unchanged lossless PNG samples."""
import base64, csv, json, sys, io
from PIL import Image
from pathlib import Path
from summary import SCENES, MODES

HERE=Path(__file__).resolve().parent

def build(path):
    manifest=json.loads((HERE.parents[1]/'clips.json').read_text())
    with (path/'summary.csv').open() as f:
        rows=list(csv.DictReader(f))
    scene_data={}
    for scene in SCENES:
        clip,index=('freestyle',748) if scene=='freestyle-peak' else (
            manifest['tests'][scene]['clip'],manifest['tests'][scene]['start'])
        m=manifest[clip]
        info={k:m[k] for k in ['title','author','license','source_url','license_url']}
        info.update(index=index+3,images={})
        for mode in MODES:
            p=path/'runs'/scene/('half/display.png' if mode=='restored' else mode+'/sample.png')
            data=p.read_bytes()
            if data[16:24]!=bytes.fromhex('0000078000000438'):
                raise ValueError(f'Unexpected sample {p}')
            # Preserve the exact RGB sample while keeping the offline file small.
            original=Image.open(io.BytesIO(data)).convert('RGB')
            buf=io.BytesIO()
            original.save(buf,format='WEBP',lossless=True,method=2)
            if original.tobytes()!=Image.open(buf).convert('RGB').tobytes():
                raise ValueError(f'RGB mismatch in {p}')
            info['images'][mode]='data:image/webp;base64,'+base64.b64encode(buf.getvalue()).decode()
        scene_data[scene]=info
    js=json.dumps(dict(rows=rows,scenes=scene_data),ensure_ascii=False).replace('</','<\\/')
    html=(HERE/'viewer.html.in').read_text()
    (path/'color.html').write_text(html.replace('/*MEASUREMENTS*/',js))
if __name__=='__main__':
    build(Path(sys.argv[1]))
