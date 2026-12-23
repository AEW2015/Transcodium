"""D stride regression on the file corpus and two recorded camera frames per size."""
from verify import (ct, np, json, csv, sha, sample, compare, reject, resource, hashlib,
                    HERE, ROOT, LENGTH, HostArea480, resize360)
from D.fast import pack as candidate
from D import lpc7d as stock


def main():
    assert stock.np is np and stock.STRIDE == 640
    reject(candidate.Tiler, 960, 540)
    cases, results = [], []
    for w,h in stock.SHAPES:
        n = w*h*3//2
        fast = candidate.Tiler(w,h)
        scratch = fast.pack(bytes(n))
        address = ct.addressof(scratch)
        assert ct.sizeof(scratch)==len(scratch)==LENGTH
        reject(fast.pack,bytes(n-1))
        reject(fast.pack,bytes(n+1))
        reject(fast.pack,memoryview(scratch).cast('B')[:n])
        reject(fast.pack,memoryview(bytes(n*2))[::2])
        second = candidate.Tiler(w,h)
        assert ct.addressof(second.pack(bytes(n))) != address
        def check(got,want):
            assert got is scratch and ct.addressof(got)==address
            assert compare(got,want,LENGTH)==0
        random = np.random.default_rng(2402).integers(0,256,n,dtype=np.uint8)
        for data in (random,bytes(n),bytes([255])*n,bytearray(random),memoryview(b'x'+bytes(random))[1:],bytes(n)):
            check(fast.pack(data),stock.pack(data,w,h))
        stock.np = None
        try: check(fast.pack(random),stock.pack(random,w,h))
        finally: stock.np = np
        count = 0
        rows = []
        for i in range(1,17):
            tag = f'{i:02d}'
            sha256 = hashlib.sha256()
            meta = json.loads((ROOT/f'evidence/boardC/C-{h}p30/{tag}/encode.json').read_text())
            assert len(meta['source_frames'])==30
            with (ROOT/f'work/{tag}-{h}p30-30.i420').open('rb') as f:
                for k in range(30):
                    raw = memoryview(f.read(n))
                    sha256.update(raw)
                    if k%2:
                        want,b,bf = sample(stock.pack,raw,w,h)
                        got,a,af = sample(fast.pack,raw)
                    else:
                        got,a,af = sample(fast.pack,raw)
                        want,b,bf = sample(stock.pack,raw,w,h)
                    check(got,want)
                    del want
                    rows.append((b,a,bf,af))
                    count += 1
            assert sha256.hexdigest()==meta['native_sha256']
            cases.append(dict(group='file-'+tag,width=w,height=h,frames=30,native_sha256=sha256.hexdigest()))
        mat = np.asarray(rows)
        result = dict(group='16-files',layout='D',width=w,height=h,frames=count)
        for k,name in enumerate(('stock','tiler')):
            result[name+'_median_ms'],result[name+'_p95_ms']=np.percentile(mat[:,k],[50,95]).round(6)
            result[name+'_minor_faults']=int(mat[:,k+2].sum())
        results.append(result)
        print(result,flush=True)
        group = 'boardC-live1' if h==360 else 'boardC-live3'
        camera = ROOT/f'evidence/{group}/C-{h}p30/cam'
        meta = json.loads((camera/'encode.json').read_text())
        assert meta['live'] and meta['source_frames'][:2]==[0,1]
        if h==480:
            assert meta['capture']['library_sha256']==sha(ROOT/'B/build/camera_area.so')
        convert = resize360 if h==360 else HostArea480()
        sha256 = hashlib.sha256()
        with (camera/'live.i420').open('rb') as f:
            for _ in range(2):
                raw = convert(f.read(3110400))
                sha256.update(raw)
                check(fast.pack(raw),stock.pack(raw,w,h))
        cases.append(dict(group=group,width=w,height=h,source_frames=[0,1],frames=2,native_sha256=sha256.hexdigest()))
    report=dict(layout='D',ts_sha256=sha(HERE/'verify_d.py'),helpers_sha256=sha(HERE/'verify.py'),
                tiler_so_sha256=sha(candidate.LIBRARY),adapter_sha256=sha(HERE/'../../D/fast/pack.py'),
                oracle_sha256=sha(HERE/'../../D/lpc7d.py'),envelope_bytes=LENGTH,
                peak_RSS_KiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                checks='Identical full transport to D.lpc7d.pack, native stream digests verified for all complete file clips',
                compared_frames=sum(x['frames'] for x in cases),cases=cases)
    (HERE/'verify-D.json').write_text(json.dumps(report,indent=2)+'\n')
    with (HERE/'speed-D.csv').open('w',newline='') as f:
        out = csv.DictWriter(f,fieldnames=list(results[0]))
        out.writeheader()
        out.writerows(results)
    print('PASS D',report['compared_frames'],'frames',report['peak_RSS_KiB'],'KiB peak RSS')


if __name__=='__main__':
    if not __debug__: raise RuntimeError('tests require assertions')
    main()
