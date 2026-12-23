"""Cross-check both quantizer screens with two decoders at their coded dimensions."""
from pathlib import Path
import csv, hashlib, subprocess,sys
from quant_search import STEPS

def sha(x):
    return hashlib.sha256(x).hexdigest()

ff=Path(sys.executable).with_name('ffmpeg')
writer=csv.writer(sys.stdout)
writer.writerow(['height','scene','q','frames','obu_sha256','i420_padded_sha256','model_sha256'])
for h,w in ((360,640),(540,960)):
    for q in STEPS:
        work=Path('build/quant')/str(q)
        binary=Path('build/obj_dir/Vfpv_a') if q==160 else work/'obj/Vfpv_a'
        if h==540:work=work/'540'
        for i in range(1,17):
            scene=f'{i:02d}'
            path=work/f'{scene}.obu'
            obu=path.read_bytes()
            if q==160:
                baseline=Path('../evidence/sim')/f'A-{h}p30'/scene/'stream.obu'
                assert baseline.read_bytes().startswith(obu)
            def decode(codec):
                return subprocess.check_output([str(ff),'-v','error','-xerror','-nostdin','-threads','1','-c:v',codec,
                    '-err_detect','explode','-f','obu','-i',path,'-threads','1','-fps_mode','passthrough',
                    '-pix_fmt','yuv420p','-f','rawvideo','-'])
            a=decode('libdav1d')
            b=decode('libaom-av1')
            assert a==b and len(a)==w*((h+63)//64)*64*3//2*3
            writer.writerow([h,scene,q,3,sha(obu),sha(a),sha(binary.read_bytes())])
