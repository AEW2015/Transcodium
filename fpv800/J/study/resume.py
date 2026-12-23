"""Resume interrupted synthetic replay only on an independent key boundary."""
from pathlib import Path
import sys,struct,subprocess
from prepare import BUILD,SIM,NATIVE,N,LAST,require,sha

def resume(scene):
    d=BUILD/'runs'/scene
    require(not (d/'encoded').exists(),'already complete')
    src=d/'native.i420'
    records=d/'last.bin'; tiles=d/'tiles.bin'
    require(src.stat().st_size==N*NATIVE,'truncated input')
    require(sha(SIM)==(BUILD/'binary.sha256').read_text().split()[0],'different simulator')
    frames=0; valid=0
    with tiles.open('rb') as f:
        for j in range(N):
            header=f.read(24)
            if len(header)<24: break
            n,t,first,key,rd,wr=struct.unpack('<6I',header)
            if len(f.read(n))<n or records.stat().st_size<(j+1)*LAST: break
            require(0<n<=8192 and key==(j%30==0) and wr==LAST and rd==(0 if key else LAST),'bad checkpoint')
            if j%30==29: frames=j+1; valid=f.tell()
    require(0<frames<N,'no completed group')
    print('resuming',scene,frames,flush=True)
    with src.open('rb') as f,(d/'tail.i420').open('wb') as dest:
        f.seek(frames*NATIVE)
        while chunk:=f.read(1048576): dest.write(chunk)
    subprocess.run([SIM,d/'tail.i420',d/'tiles.end',d/'last.end'],check=True)
    require((d/'last.end').stat().st_size==(N-frames)*LAST,'bad record count')
    for file,keep,addition in [(tiles,valid,'tiles.end'),(records,frames*LAST,'last.end')]:
        path=d/(file.name+'.new')
        with path.open('wb') as out,file.open('rb') as old,(d/addition).open('rb') as extra:
            while keep:
                chunk=old.read(min(keep,1048576));require(chunk,'short file')
                out.write(chunk);keep-=len(chunk)
            while chunk:=extra.read(1048576):out.write(chunk)
        path.replace(file)
    (d/'encoded').write_text(sha(SIM)+'\n')
if __name__=='__main__': resume(sys.argv[1])
