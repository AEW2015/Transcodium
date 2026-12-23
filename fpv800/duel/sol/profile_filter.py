"""Hot-path timings, impulse/corner tests and exact raw OpenCV comparison."""
from trial import data,np,size,time,w,h,Policy,sha,HERE,json
import cv2,sys
cv2.setNumThreads(1)
def validate(settings=None):
    trainer=Policy(w,h)
    if settings:trainer.radius,trainer.cap,trainer.amount,trainer.gain=settings
    yuv=data('01')[0]
    k=2*trainer.radius+1
    frames=np.memmap(yuv,np.uint8,'r',shape=(90,size))
    def check(raw):
        v,g=trainer.apply(memoryview(raw).toreadonly())
        assert len(v)==size and v.readonly and g==trainer.gain
        y=raw[:w*h].reshape(h,w)
        blurry=cv2.blur(y,(k,k))
        field=y.astype(np.int16)
        neighbors=field[4:476:8,:846:8]+field[4:476:8,8::8]+field[:472:8,4:850:8]+field[8::8,4:850:8]
        a=np.minimum(16,np.abs(field[4:476:8,4:850:8]-((neighbors+2)>>2)))
        amount=trainer.amount or max(12,min(16,4+(2*int(a.sum())+a.size//2)//a.size))
        cap=trainer.cap or 2*amount
        delta=(y.astype(np.int16)-blurry)*amount+8
        ref=y+np.clip(delta>>4,-cap,cap)
        assert v[w*h:]==memoryview(raw[w*h:])
        ref=np.clip(ref,16,235).astype(np.uint8)
        assert v[:w*h]==memoryview(ref).cast('B'),np.sum(ref.ravel()!=np.frombuffer(v,np.uint8,count=w*h))
    for x in (0,16,128,235,255):check(np.full(size,x,np.uint8))
    check(np.random.default_rng(7).integers(0,256,size,np.uint8))
    for x in frames[:8]:check(x)
    timing=[]
    for turn in range(6):
        for raw in frames:
            buf=memoryview(raw).toreadonly()
            start=time.perf_counter_ns()
            _,gain=trainer.apply(buf)
            timing.append((time.perf_counter_ns()-start)*1e-6)
    return dict(radius=trainer.radius,cap=trainer.cap or [24,32],amount=trainer.amount or [12,16],
                unit='amount / 16; endpoints denote the allowed range',gain=gain,
                n=len(timing),p_ms=np.percentile(timing,[50,95,99,100]).tolist(),
                percentiles=[50,95,99,100],policy=sha(HERE/'policy.py'),helper=sha(HERE/'detail.so'))
if __name__=='__main__':
    config=list(map(int,sys.argv[1:])) if len(sys.argv)>1 else None
    report=validate(config)
    print(report)
    if not config:(HERE/'profile.json').write_text(json.dumps(report,indent=2))
