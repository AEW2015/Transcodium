"""Inspect alternate quality metrics on the same short assessment windows."""
from pathlib import Path
from tune import np,ORIG,HERE,ROOT,FFCMD,SIZE,subprocess,csv,json,tempfile,sha
import sys
def detail(d):
    folder=Path(d)
    result=json.loads((folder/'results.json').read_text())
    assert sha(folder/'stream.obu')==result['obu_sha256']
    if (folder/'alternate.json').exists():return json.loads((folder/'alternate.json').read_text())
    n,i,h,w,j=[result[k] for k in ('frames','scene','height','width','start')]
    assert 0<=j<j+n<=90
    with (folder/'stream.csv').open() as csvf:
        rows=list(csv.DictReader(csvf))
    assert len(rows)==n
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        src=Path(tmp)/'ref.i420'
        with (ORIG/f'{i}.i420').open('rb') as f, src.open('wb') as dst:
            f.seek(j*SIZE)
            for k in range(n):
                assert dst.write(f.read(SIZE))==SIZE
        ref=np.memmap(src,dtype=np.uint8,mode='r',shape=(n,SIZE))
        log=Path(tmp)/'m.json'
        base=['-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30','-i']
        meter=[*FFCMD,*base,'pipe:0','-threads','1',*base,src,'-filter_complex_threads','1','-filter_complex',
            '[0:v][1:v]libvmaf=model=version=vmaf_v0.6.1neg:n_threads=1:feature=name=psnr:log_fmt=json:'
            f'log_path={log}:shortest=1:repeatlast=0','-threads','1','-f','null','-']
        dec=[*FFCMD,'-c:v','libdav1d','-f','obu','-i',folder/'stream.obu','-vf',f'crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1',
            '-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
        rmse=[]; chroma=[]; clamp=[]
        with subprocess.Popen(meter,stdin=subprocess.PIPE) as m, subprocess.Popen(dec,stdout=subprocess.PIPE) as o:
            k=0
            for f in range(-1,n):
                yuv=bytes([16])*2073600+bytes([128])*1036800 if f<0 else o.stdout.read(SIZE)
                assert len(yuv)==SIZE
                while k<n and int(rows[k]['displayed'])==f:
                    m.stdin.write(yuv)
                    q=np.frombuffer(yuv,np.uint8)
                    diff=q.astype(np.float32)-ref[k]
                    e=np.square(diff)
                    rmse.append(np.sqrt(np.mean(e[:2073600])))
                    chroma.append(np.sqrt(np.mean(e[2073600:])))
                    y=q[:2073600]
                    clamp.append(np.mean((y<=1)|(y>=254)))
                    k+=1
            m.stdin.close()
            assert not o.stdout.read(1)
            assert k==n and o.wait(timeout=10)==m.wait(timeout=10)==0
        data=json.loads(log.read_text())['frames']
        assert len(data)==n
        ret={key:float(np.mean([p['metrics'][key] for p in data])) for key in ('vmaf','psnr_y','psnr_cb','psnr_cr')}
        ret['vmaf_neg']=ret.pop('vmaf')
        ret.update(d50_vmaf=result['d50_vmaf'],d50_ssim=result['d50_ssim'],rmse_y=float(np.mean(rmse)),rmse_uv=float(np.mean(chroma)),extremes_percent=float(np.mean(clamp)*100))
        (folder/'alternate.json').write_text(json.dumps(ret,indent=2))
        return ret

if __name__=='__main__':
    for path in sys.argv[1:]:
        r=detail(Path(path).resolve())
        print(Path(path).name,*[round(r[k],4) for k in ('d50_vmaf','vmaf_neg','d50_ssim','rmse_y','rmse_uv','extremes_percent')],flush=True)
