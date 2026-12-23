"""Independent test oracles. Production extraction does not use these paths."""
from collections import defaultdict
import subprocess
from mi import (ROOT, EVIDENCE, VECTORS, Path, np, csv, json, digest, filehash,
                check_packet, require, sys)

FF = Path(sys.executable).with_name('ffmpeg')
SKIP = ROOT/'E/skip'


def known_skips(plain=False):
    """Use independently observed retained coefficient levels and RTL skip symbols."""
    proof=json.loads((SKIP/'results.json').read_text())
    require(proof['status']=='PASS' and filehash(SKIP/'frames.csv')==proof['details_sha256'],
            'skip fixtures not verified')
    scenes=defaultdict(list)
    with (SKIP/'frames.csv').open() as f:
        for row in csv.DictReader(f):
            scenes[row['scene'],int(row['height']),int(row['q'])].append(row)
    for entry in proof['tests']:
        scene,h,q=entry['scene'],entry['height'],entry['q']
        w,n=entry['width'],entry['frames']
        stem=SKIP/f'build/{scene}-{h}-{q}'
        packed=stem.with_suffix('.levels')
        encoded=stem.with_suffix('.plain.obu' if plain else '.skip.obu').read_bytes()
        check='original_obu_sha256' if plain else 'skip_obu_sha256'
        require(digest(encoded)==entry[check] and filehash(packed)==entry['packed_levels_sha256'],
                f'{stem} bad fixture digest')
        # Each Morton-ordered 16x16 block has eighteen rows of ten packed
        # coefficient bytes. Interleaved x,y bits become ordinary row order.
        sy,sx=(h+63)//64,(w+63)//64
        retained=np.fromfile(packed,np.uint8).reshape(n,sy,sx,2,2,2,2,180)
        empty=~retained.any(-1).transpose(0,1,3,5,2,4,6).reshape(n,sy*4,sx*4)
        rows=scenes[scene,h,q]
        require(len(rows)==n,'missing fixture rows')
        frames=[]
        start=0
        for i,row in enumerate(rows):
            key=int(row['key'])
            end=start+int(row['bytes_original' if plain else 'bytes_skip'])
            data=encoded[start:end]
            check_packet(data,w,h,q,key)
            require(int(row['frame'])==i and digest(data)==row[check],'fixture frame identity')
            expected=empty[i] & (key==0)
            require(int(expected.sum())==int(row['skipped']),'skip count vs observed levels')
            neighbors=np.zeros(expected.shape,np.uint8)
            neighbors[1:] += expected[:-1]
            neighbors[:,1:] += expected[:,:-1]
            for ctx in range(3):
                require(int((expected & (neighbors==ctx)).sum())==int(row[f'skip{ctx}']),
                        f'{stem} frame {i} skip context {ctx}')
            frames.append((data,key,np.zeros_like(expected) if plain else expected))
            start=end
        require(start==len(encoded),'trailing skip fixture data')
        yield scene,w,h,q,frames


def selected_vectors(native,previous,w,h,gain):
    """All nine SADs, using only valid visible luma. Index zero wins ties."""
    rows,cols=previous.shape[:2]
    yy,xx=np.indices((rows,cols))
    samples_y=(h-16*yy).clip(0,16)
    samples_x=(w-16*xx).clip(0,16)
    count=samples_x*samples_y
    valid=((np.arange(rows*16)[:,None]<h) & (np.arange(cols*16)[None,:]<w))
    src=np.zeros(valid.shape,np.int16)
    src[:h,:w]=native
    src=src.reshape(rows,16,cols,16).transpose(0,2,1,3)
    pixels=valid.reshape(rows,16,cols,16).transpose(0,2,1,3)
    scores=[]
    for k,(dy,dx) in enumerate(VECTORS):
        x=16*(xx+dx)
        y=16*(yy+dy)
        allowed=(count>0)&(x>=0)&(y>=0)&(x+samples_x<=w)&(y+samples_y<=h)
        ref=np.roll(previous,(-dy,-dx),axis=(0,1))
        costs=(np.abs(src-ref)*pixels).sum((2,3),dtype=np.int32)
        if k:
            costs[~allowed]=65536
        scores.append(costs)
    result=np.argmin(scores,axis=0)
    gain_total=scores[0]-np.min(scores,axis=0)
    return np.where(gain_total>=count*gain,result,0).astype(np.uint8)


def blocks(raw,w,h):
    """Return padded Y, U and V in raster block order."""
    out=[]
    for offset,s in [(0,1),(w*h,2),(w*h*5//4,2)]:
        plane=raw[offset:offset+w*h//(s*s)]
        out.append(plane.reshape(h//16,16//s,w//16,16//s).transpose(0,2,1,3))
    return out


def known_vectors(directory,meta,units):
    """Test only. A separate dav1d decode supplies the old YUV before replacement."""
    w,h=meta['width'],meta['height']
    cw,ch=(w+63)//64*64,(h+63)//64*64
    n=len(units)
    require(not meta['live'] and n==meta['timeline']==30 and meta['fps']==30,
            'oracle expects a native 30-picture replay')
    native=ROOT/f"work/{meta['scene']}-{h}p30-30.i420"
    require(filehash(native)==meta['native_sha256'],'native source does not match receipt')
    src=np.memmap(native,np.uint8,'r',shape=(n,w*h*3//2))
    code=meta['gain_code']
    require(0<=code<128 or code==255,'oracle only supports constant gain')
    gain=2 if not code else code-1
    run=[str(FF),'-nostdin','-hide_banner','-v','error','-xerror','-threads','1',
         '-filter_threads','1','-c:v','libdav1d','-f','obu','-i',str(directory/'stream.obu'),
         '-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
    raw=subprocess.check_output(run,timeout=30)
    require(len(raw)==n*cw*ch*3//2,'dav1d frame count')
    archive=ROOT/meta['arch']/'results/last.json'
    if archive.is_file():
        receipts=json.loads(archive.read_text())['groups']
        group=str(directory.parent.parent.relative_to(ROOT))
        key=str(directory.relative_to(directory.parent.parent))
        if group in receipts and key in receipts[group]['reports']:
            r=receipts[group]['reports'][key]
            require(digest(raw)==r['decoded_sha256'] and r['obu_sha256']==meta['obu_sha256'],
                    'picture hash differs from prior LAST verification')
    decoded=np.frombuffer(raw,np.uint8).reshape(n,-1)
    y,x=np.indices((ch//16,cw//16))
    offsets=np.array(VECTORS)
    previous=None
    for i,(row,_) in enumerate(units):
        current=blocks(decoded[i],cw,ch)
        expected=np.zeros(y.shape,np.uint8)
        unchanged=np.zeros(y.shape,bool)
        if not int(row['key']):
            if meta['arch']=='F' and code!=255:
                expected=selected_vectors(src[i,:w*h].reshape(h,w),previous[0],w,h,gain)
            loc=offsets[expected]
            ry,rx=y+loc[...,0],x+loc[...,1]
            unchanged.fill(True)
            for earlier,now in zip(previous,current):
                unchanged &= (earlier[ry,rx]==now).all((2,3))
        yield expected,unchanged
        previous=current
