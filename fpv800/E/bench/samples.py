"""Bundle original hardware AV1 payloads from the matched 480p flight runs."""
from pathlib import Path
import csv,hashlib,json,os,zipfile
ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'E/results'
def digest(b):return hashlib.sha256(b).hexdigest()
def read(p):return json.loads(p.read_text())
def main():
    dst=OUT/'flight-AV1.zip'
    tmp=dst.with_suffix('.partial')
    items={}; summary=[]
    help_text="""# Native hardware streams

The two 480p motion-search encoders ran on a CertusPro-NX LFCPNX-100.
F9-90 uses only FPGA RAM for LAST. H9-90 uses onboard LPDDR4.
Both received the same I420 inputs at 854 × 480. Pictures are coded on a
64-pixel grid. Display the upper-left 854 × 480 region at 30 Hz.

Example playback from the extracted directory

    ffplay -f obu -vf 'crop=854:480:0:0,setpts=N/(30*TB)' F9-90/01-Bando.obu

The .obu files contain the exact AV1 packets sent by the benchmark harness,
including the host-generated framing. Each begins with an independent key.
The adjacent .csv gives the byte count, key flag, timing and hardware
reconstruction check for each frame in order. Only LPDDR4 has AXI telemetry.
These streams are unpaced. Real-time review uses the accompanying report's
modeled 50 ms presentation schedule. No radio or display was measured.

See manifest.json for the actual FPGA and input digests, counts and rates.
"""
    items['README.md']=help_text.encode()
    for scene in ('01','02'):
        match=None
        for a,route in [('F','route1'),('H','route63')]:
            d=ROOT/f'evidence/board{a}-refresh-full/{a}-480p30'/scene
            m=read(d/'encode.json')
            assert m['image']==digest((ROOT/a/'build'/route/'routed.bit').read_bytes())
            assert m['gain_code']==9 and m['source_frames']==list(range(m['timeline']))
            assert (m['fps'],m['width'],m['height'])==(30,854,480)
            identity=m['name'],m['native_sha256'],m['keys']
            if match is None:match=identity
            assert match==identity
            stem=f"{a}9-90/{scene}-"+m['name'].replace(' ','-')
            for ext,field in [('obu','obu_sha256'),('csv','trace_sha256')]:
                raw=(d/('stream.'+ext)).read_bytes()
                assert m[field]==digest(raw)
                items[stem+'.'+ext]=raw
            with (d/'stream.csv').open() as f:rows=list(csv.DictReader(f))
            assert len(rows)==m['timeline'] and sum(int(r['bytes']) for r in rows)==len(items[stem+'.obu'])
            assert [i for i,r in enumerate(rows) if int(r['key'])]==m['keys']
            summary.append(dict(path=stem,frames=len(rows),kbps=0.24*len(items[stem+'.obu'])/len(rows),
                    **{k:m[k] for k in ('arch','image','name','fps','width','height','gain_code','keys',
                                       'native_sha256','obu_sha256','trace_sha256')}))
    items['manifest.json']=(json.dumps(summary,indent=2)+'\n').encode()
    items['SHA256SUMS']=''.join(digest(b)+'  '+name+'\n' for name,b in items.items()).encode()
    with zipfile.ZipFile(tmp,'w') as z:
        for name,b in items.items():
            info=zipfile.ZipInfo(name,date_time=(2026,12,21,0,0,0))
            z.writestr(info,b,compress_type=zipfile.ZIP_DEFLATED,compresslevel=2)
    with zipfile.ZipFile(tmp) as z:
        assert z.testzip() is None and all(z.read(k)==v for k,v in items.items())
    os.replace(tmp,dst)
    print(dst.name,digest(dst.read_bytes()),sum(x['frames'] for x in summary),'pictures')
if __name__=='__main__':main()
