"""Backpressure the entropy byte sink and compare every padded reconstructed pixel."""
from pathlib import Path
import os,struct,sys,subprocess,hashlib,json
here=Path(__file__).resolve().parent
root=here.parent
sys.path.insert(0,str(root/'B'))
from encode import packet
d=here/'build'
ff=Path(sys.executable).with_name('ffmpeg')
trace=d/'stalls.tiles'
recon=d/'stalls.i420'
subprocess.run([d/'obj_dir/Vonchip_top',root/'work/01-480p30-30.i420','854','480','30','160','30',trace],
    env={**os.environ,'B_STALLS':'1','B_RECON':str(recon)},check=True)
stream=bytearray()
with trace.open('rb') as f:
    for i in range(30):
        size,t,first,key,r,w=struct.unpack('<6I',f.read(24))
        assert key==(i==0)
        stream+=packet(f.read(size),854,480,160,key)
    assert not f.read()
gold=recon.read_bytes()
assert len(gold)==30*896*512*3//2
for codec in ('libdav1d','libaom-av1'):
    actual=subprocess.check_output([ff,'-v','error','-xerror','-threads','1','-c:v',codec,'-f','obu','-i','-',
                                   '-filter_threads','1','-vf','crop=896:512:0:0,settb=1/30,setpts=N','-fps_mode','passthrough',
                                   '-enc_time_base','filter','-pix_fmt','yuv420p','-threads','1','-f','rawvideo','-'],input=stream)
    assert actual==gold,codec
info={'source':'Bando 0–29','codec':'AV1','output_ready':'t % 7 > 1','exact_decoders':['libdav1d','libaom-av1'],
    'frames':30,'padded_i420_bytes':len(gold),'reconstruction_sha256':hashlib.sha256(gold).hexdigest(),
    'obu_sha256':hashlib.sha256(stream).hexdigest(),'kbps':len(stream)*.008}
(here/'stalls.json').write_text(json.dumps(info,indent=2)+'\n')
print(info)
