"""Report the isolated B retest separately from the original A/B matrix."""
from totals import *
from score import ProcessPoolExecutor,score_dir
import multiprocessing as mp
from board_run import convert
groups=['confirm']+[f'confirm-live{j}' for j in range(1,7)]
def camera_check(d):
    m=jread(d/'encode.json')
    ids=set(m['source_frames'])
    native=hashlib.sha256()
    with (d/'live.i420').open('rb') as f:
        for i in range(90):
            raw=f.read(SIZE)
            assert len(raw)==SIZE
            if i in ids:native.update(convert(raw,m['width'],m['height']))
    assert native.hexdigest()==m['native_sha256']
    return m['capture']['resize']
def main():
    dirs=[p.parent for g in groups for p in sorted((E/g).glob('*/*/encode.json'))]
    assert len(dirs)==38
    with ProcessPoolExecutor(6,mp_context=mp.get_context("spawn")) as ex:
        for msg in ex.map(score_dir,dirs):print(msg,flush=True)
    results=collect('confirm')
    for q in results:
        p=Path(f"B-{q['height']}p30")/q['scene']
        other=jread(E/'board-extended'/p/'score.json')
        assert q['src_sha256']==other['src_sha256']
        q.update(same_obu=q['stream_sha256']==other['stream_sha256'])
    savecsv(D/'confirm-scenes.csv',results)
    profiles=group_rows(results)
    for q in profiles:q['same_obu']=sum(x['same_obu'] for x in results if x['height']==q['height'])
    savecsv(D/'confirm-profiles.csv',profiles)
    cam=[]
    for j,g in enumerate(groups[1:],1):
        row,=collect(g)
        row.update(order=j,resize=camera_check(next((E/g).glob('B-*/cam'))))
        cam.append(row)
    savecsv(D/'confirm-camera.csv',cam)
    tallies=[]
    for height,method in ((360,'OpenCV area'),(480,'OpenCV area'),(480,'AVX2 area')):
        pair=[r for r in cam if r['height']==height and r['resize']==method]
        assert len(pair)==2
        tt=[jread(E/x['group']/f'B-{height}p30/cam/scores.json') for x in pair]
        percent=lambda k:float(np.percentile([v for t in tt for v in t[k]],95))
        count=lambda k:sum(x[k] for x in pair)
        tallies.append(dict(height=height,resize=method,frames=count('frames'),coded=count('coded'),gaps=count('gaps'),
          skips=count('encode_skips'),kbps=sum(x['wall_s']*x['kbps'] for x in pair)/count('wall_s'),input_fps=mean(x['camera_fps'] for x in pair),
          actual_fps=mean(x['actual_fps'] for x in pair),ready_ms=percent('service_ms'),wire_ms=percent('delay_ms'),
          late=count('d50_late'),unused=count('d50_unused'),vmaf=mean(x['held_vmaf'] for x in pair),d50_vmaf=mean(x['d50_vmaf'] for x in pair),
          ssim=mean(x['held_ssim'] for x in pair),d50_ssim=mean(x['d50_ssim'] for x in pair)))
    savecsv(D/'confirm-live.csv',tallies)
    verify=json.loads(subprocess.check_output([sys.executable,'-B','review/protocol.py','board-extended',*groups]))
    assert all(r['encodes']==r['verified'] for r in verify['groups'].values()) and not verify['issues']
    (D/'confirm-checks.json').write_text(json.dumps(verify,indent=1))
    print('PASS',tallies)
if __name__=='__main__':main()
