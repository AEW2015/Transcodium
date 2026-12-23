"""Check A hardware packet logs against the sweep models and the live RTL replay."""
from bisect import bisect_right
import csv
import hashlib
import json
from pathlib import Path

A = Path(__file__).resolve().parent
E = A.parent/'evidence'
SHAPES = ((640,360),(854,480),(960,540),(1280,720),(1920,1080))
RATES = (30,24,20,15)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def packets(d):
    m = json.loads((d/'encode.json').read_text())
    with (d/'stream.csv').open() as f:
        rows = list(csv.DictReader(f))
    assert m['trace_sha256'] == sha(d/'stream.csv')
    assert m['obu_sha256'] == sha(d/'stream.obu')
    assert len(rows) == len(m['source_frames'])
    assert [int(r['frame']) for r in rows] == list(range(len(rows)))
    assert sum(int(r['bytes']) for r in rows) == (d/'stream.obu').stat().st_size
    return m, rows


def verify(group, h, fps, scenes):
    base = E/group/f'A-{h}p{fps}'
    model = 'extended' if group == 'board-extended' else 'sim' if fps == 30 else 'alt'
    records = byte_count = 0
    audit = hashlib.sha256()
    for scene in scenes:
        d = base/scene
        m, rows = packets(d)
        assert m['image'] == image and m['adapter'] == adapter
        assert m['height'] == h and m['fps'] == fps
        profile = SHAPES.index((m['width'], h)) + 8*RATES.index(fps)
        assert len(set(r['frame_id'] for r in rows)) == len(rows)
        for r in rows:
            assert int(r['frame_id']) >> 56 == profile
            assert int(r['key']) == int(r['requests']) == 1 and int(r['q']) == 160
            assert int(r['read_bytes']) == int(r['write_bytes']) == 0
            assert int(r['start_ns']) <= int(r['ioctl_start_ns']) < int(r['ioctl_end_ns']) <= int(r['done_ns'])
        if group == 'board-live':
            proof = live[h]
            assert m['live'] and proof['matches'] == len(rows)
            assert proof['capture_sha256'] == sha(d/'encode.json')
        else:
            ref = E/model/base.name/scene
            proof, rtl = packets(ref)
            assert not m['live'] and m['same_as_core']
            assert all(m[k] == proof[k] for k in ('fps','width','height','scene','timeline','source_frames'))
            assert [int(r['bytes']) for r in rtl] == [int(r['bytes']) for r in rows]
            assert (d/'stream.obu').read_bytes() == (ref/'stream.obu').read_bytes()
        assert proof['obu_sha256'] == m['obu_sha256'] and proof['native_sha256'] == m['native_sha256']
        for k in ('native_sha256','obu_sha256','trace_sha256'):
            audit.update(bytes.fromhex(m[k]))
        records += len(rows)
        byte_count += (d/'stream.obu').stat().st_size
    stats = dict(group=group, height=h, fps=fps, scenes=len(scenes), matches=records,
                 bytes=byte_count, native_obu_trace_digest=audit.hexdigest())
    if group == 'board-live':
        # (t - 1 s, t] at each packet-ready timestamp t after the first second.
        end = [int(r['done_ns']) for r in rows]
        sizes = [int(r['bytes']) for r in rows]
        origin = m['capture']['raw'][0]['dequeue_ns']
        bins = [sum(sizes[bisect_right(end, t-10**9):j+1]) for j,t in enumerate(end) if t-origin >= 10**9]
        stats.update(full_windows=len(bins), above_100000=sum(x>100000 for x in bins),
                     peak_window_bytes=max(bins), peak_frame_bytes=max(sizes))
    return stats


if __name__ == '__main__':
    image = sha(A/'build/route/routed.bit')
    adapter = sha(A/'lpc7a.py')
    verify_live = json.loads((A/'experiments/live-parity.json').read_text())
    assert verify_live['bitstream_sha256'] == image
    live = {r['h']: r for r in verify_live['clips']}
    clips = [f'{i:02d}' for i in range(1,17)]
    runs = []
    for w,h in SHAPES:
        for fps in RATES if h <= 480 else RATES[:1]:
            runs.append(verify('board', h, fps, clips+['cam']))
        if h <= 480:
            runs.append(verify('board-extended', h, 30, clips))
        runs.append(verify('board-live', h, 30, ['cam']))
    results = dict(image=image, adapter=adapter, matches=sum(r['matches'] for r in runs), tests=runs)
    (A/'experiments/board-parity.json').write_text(json.dumps(results,indent=2)+'\n')
    print('PASS',results['matches'],'packet matches across',sum(r['scenes'] for r in runs),'traces')
