"""Create a local three-way viewing copy. Only the decoded native streams are scored."""
from score import *
import cv2
cv2.setNumThreads(1)
out=ROOT/'reports'
def make(group):
    tag='CORE RTL' if group=='sim' else 'BOARD'
    dest=out/f'{group}-comparison.mp4'
    prefix=[*BASE,'-f','rawvideo','-pix_fmt','bgr24','-video_size','1920x464','-framerate','30','-i','-','-an','-c:v','libx264','-threads','2','-crf','17','-preset','veryfast','-pix_fmt','yuv420p','-movflags','+faststart','-y',dest]
    def label(img,text,x,y,s=0.85,c=(238,243,248)):
        cv2.putText(img,text,(x,y),cv2.FONT_HERSHEY_SIMPLEX,s,c,2,cv2.LINE_AA)
    sheet=[]
    with subprocess.Popen(prefix,stdin=subprocess.PIPE) as enc:
        for j,(code,title) in enumerate(SCENES.items()):
            streams=[E/group/f'{a}-480p30'/code/'stream.obu' for a in 'AB']
            raw=path(code,1080,30,30).read_bytes()
            frames=[raw]+[decode(p,854,480) for p in streams]
            data=[json.loads(p.with_name('encode.json').read_text()) for p in streams]
            assert all(len(x)==SIZE*30 for x in frames)
            pic=np.full((464,1920,3),(34,21,9),np.uint8)
            label(pic,'SOURCE    /    1080p',20,37)
            for k,name in [(1,'A    ON-CHIP'),(2,'B    EXTERNAL')]:
                label(pic,name+'    /    480p30',640*k+20,37,c=(250,196,107) if k==1 else (197,226,84))
                label(pic,f'{data[k-1]["kbps"]:.1f} kb/s',640*k+438,37,.8)
            label(pic,code.upper()+'    '+title,20,445)
            label(pic,'TRANSCODIUM     /     '+tag+'     /     800 kb/s target     /     Aligned by input frame',737,445,.78)
            for i in range(30):
                for k,raw in enumerate(frames):
                    planes=np.frombuffer(raw,dtype=np.uint8,count=SIZE,offset=i*SIZE).reshape(1620,1920)
                    pic[52:412,k*640:(k+1)*640]=cv2.resize(cv2.cvtColor(planes,cv2.COLOR_YUV2BGR_I420),(640,360),interpolation=cv2.INTER_AREA)
                if i==15 and code in ('01','03','12','cam'): sheet.append(pic.copy())
                enc.stdin.write(pic.tobytes())
        enc.stdin.close()
        if enc.wait():raise RuntimeError('viewing copy failed')
    assert cv2.imwrite(str(out/f'{group}-samples.jpg'),np.vstack(sheet),[cv2.IMWRITE_JPEG_QUALITY,94])
    check=subprocess.run([*BASE,'-i',dest,'-progress','pipe:1','-f','null','-'],stdout=subprocess.PIPE,check=True,text=True)
    assert 'frame=510' in check.stdout.splitlines()
    print(dest.name,sha(dest),'PASS 510')
if __name__=='__main__':make(sys.argv[1])
