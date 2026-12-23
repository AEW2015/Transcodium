"""Fast-mode and altered-queue regressions using one authentic calibration capture."""
from score import *
def test(d):
    m=read(d/'encode.json');t=read(d/'scores.json')
    src=Path(m['source'])
    n=min(25,m['timeline'])
    assert n>=24 and m['source_frames']==list(range(m['timeline']))
    # Cropped decoder run via existing I420, no intermediate media saved.
    with decoder(d/'stream.obu')as dec:
        meter=Metric(src);cheap=Psnr(src)
        for i in range(m['timeline']):
            rec=dec.stdout.read(SIZE);assert len(rec)==SIZE
            if i<n:meter.write(rec);cheap.write(rec)
        assert not dec.stdout.read(1) and dec.wait()==0
    first=meter.finish(n);second=cheap.finish(n)
    assert np.array_equal(first[:,3:],second)
    selection=list(range(n));selection[0]=-1;selection[9]=8
    independent=refresh(d/'stream.obu',src,m['source_frames'],selection)
    assert np.all(independent[0]==0) and np.allclose(independent[15:-1],first[15:-1])
    print('PASS',d.name,len(selection),'frames, PSNR matches exact and changed-display fallback OK')
if __name__=='__main__':test(Path(sys.argv[1]))
