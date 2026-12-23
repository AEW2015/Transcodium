"""Receiver-only filter test. No changes to the encoded pictures or rate."""
from score import *
FILTERS={'clean':'deblock=block=16:alpha=0.18:beta=0.09:gamma=0.09:delta=0.09',
         'detail':'deblock=block=16:alpha=0.18:beta=0.09:gamma=0.09:delta=0.09,unsharp=5:5:0.7:5:5:0'}
def grade(idx,h,method):
    p=E/f'sim/B-{h}p30'/idx
    native=GEOM[h]
    ref=path(idx,1080,30,30).read_bytes()
    frames=subprocess.check_output([*BASE,'-c:v','libdav1d','-f','obu','-i',p/'stream.obu','-vf',
            f'crop={native}:{h}:0:0,{FILTERS[method]},scale=1920:1080:flags=bicubic,setsar=1','-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-'])
    pics=np.frombuffer(frames,np.uint8).reshape(30,-1)
    v,s=metrics(ref,pics,list(range(30)))
    row=dict(scene=idx,height=h,method=method,filter=FILTERS[method],vmaf=mean(v),ssim=mean(s),frames_vmaf=v,frames_ssim=s,
        **tasks(ref,pics,[15],steps=10,psm=6 if idx=='16' else 11))
    (E/'filters').mkdir(exist_ok=True)
    (E/'filters'/f'{method}-{h}-{idx}.json').write_text(json.dumps(row,indent=1))
    return f"{idx} {h} {method}: {mean(v):.2f}, {mean(s):.4f}, LK {row['track_match']}/{row['track_ref']}"
if __name__=='__main__':
    for i in sys.argv[1:]:
        for method in FILTERS:print(grade(i,int(os.environ.get('HEIGHT','360')),method),flush=True)
