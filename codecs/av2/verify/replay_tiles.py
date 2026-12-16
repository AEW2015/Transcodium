"""Replay AC tiles and verify one continuous IVF. Rolling budgets span keys."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryFile

from sequence import FRAME, write_ivf
from encoder import packet


def digest(path):
    with path.open('rb') as f:
        return file_digest(f,'sha256').hexdigest()


def replay(binary, source, start, stop, work, timed, point, count):
    # Include the next key in both groups. The first occurrence verifies
    # autonomous refresh and the second verifies clean random access.
    end = min(stop+1, count)
    folder = work/str(start)
    src = work/f'{start}.i420'
    with src.open('xb') as clip, source.open('rb') as frames:
        frames.seek(start*FRAME)
        for i in range(start,end):
            data = frames.read(FRAME)
            if len(data) != FRAME:
                raise ValueError(f'Truncated input at picture {i}')
            clip.write(data)
    with (work/f'{start}.log').open('x') as log:
        args = [binary, src, folder, '--stalls']
        if timed:
            args.append('--timed')
        subprocess.run(args,check=True,stdout=log,stderr=subprocess.STDOUT)
    src.unlink()
    with (folder/'metrics.csv').open() as rows:
        metrics = list(csv.DictReader(rows))
    if len(metrics) != end-start:
        raise ValueError(f'Wrong frame count at key {start}')
    for j,row in enumerate(metrics):
        name = f'{j:04d}.tile'
        tile = folder/name
        if (int(row['frame']),row['status'],int(row['key']),int(row['bytes'])) != (
                j, 'ok', int(j == 0 or start+j == stop), tile.stat().st_size):
            raise ValueError(f'Bad RTL metadata at {start+j}: {row}')
        if bool(int(row['fifo_peak'])) != timed:
            raise ValueError('Use a camera simulation for --timed and a planar one otherwise')
        if start+j == stop:
            if tile.read_bytes() != (point/f'{stop:04d}.tile').read_bytes():
                raise ValueError(f'Different key after refresh at {stop}')
            continue
        row['frame'] = start+j
        tile.rename(work/f'{start+j:04d}.tile')
    print('RTL_GOP_PASS',start,stop,flush=True)
    return metrics[:stop-start]


def verify(args):
    score = json.loads((args.point/'quality.json').read_text())
    if (score['limit'],score['ac_deadzone'],score['boost']) != (25,3,32):
        raise ValueError('Expected the hardware AC configuration')
    source = args.point.parent/'reference.i420'
    count = score['frames']
    if source.stat().st_size != FRAME*count or digest(source) != score['reference_sha256']:
        raise ValueError('Input length or digest mismatch')
    work = args.work
    keys = score['key_indices']
    if keys[0] != 0 or keys != sorted(set(keys)):
        raise ValueError('Invalid key list')
    if score.get('burst') or args.existing:
        # The preceding 29 tile lengths affect both kinds of picture, even
        # the key itself. Run one instance from start to finish for this take.
        if not args.existing:
            if work.exists():
                raise ValueError("Use a new output directory")
            run = [args.simulator, source, work, '--stalls']
            if args.timed:
                run.append('--timed')
            subprocess.run(run, check=True)
        with (work/'metrics.csv').open() as f:
            rows = list(csv.DictReader(f))
        if len(rows) != count:
            raise ValueError('Incomplete continuous simulation')
    else:
        work.mkdir(parents=True)
        rows = []
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            results = [pool.submit(replay,args.simulator,source,a,b,work,args.timed,args.point,count)
                       for a,b in zip(keys,keys[1:]+[count])]
            for f in results:
                rows.extend(f.result())
    packets = []
    for i,row in enumerate(rows):
        name = f'{i:04d}.tile'
        buf = (work/name).read_bytes()
        if (int(row['frame']),row['status'],int(row['key']),int(row['bytes']),
                bool(int(row['fifo_peak']))) != (i,'ok',int(i in keys),len(buf),args.timed):
            raise ValueError(f'Bad RTL metadata at {i}: {row}')
        if buf != (args.point/name).read_bytes():
            raise ValueError(f'RTL tile mismatch at {i}')
        if int(row['key']):
            key = i
        packets.append(packet(buf,i-key,ac=True,motion=score.get('motion',False),
                              adaptive=score.get('adaptive',False)))
    stream = work/'stream.ivf'
    write_ivf(stream,packets)
    if digest(stream) != score['ivf_sha256']:
        raise ValueError('RTL stream differs from the scored stream')
    if not (work/'metrics.csv').exists():
        with (work/'metrics.csv').open('x') as f:
            writer = csv.DictWriter(f,fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    if args.hash_only:
        # A 500-picture visible reconstruction would occupy another 1.56 GB.
        # Keep decoder diagnostics off the pixel pipe and check its exit status.
        with TemporaryFile() as log:
            with subprocess.Popen([args.avmdec, '--rawvideo', '-o', '-', stream],
                                  stdout=subprocess.PIPE, stderr=log) as job:
                decoded = file_digest(job.stdout, 'sha256').hexdigest()
            log.seek(0)
            diagnostics = log.read()
            if job.returncode:
                raise subprocess.CalledProcessError(job.returncode, job.args, stderr=diagnostics)
    else:
        out = work/'decoded.i420'
        run = subprocess.run([args.avmdec,'--rawvideo','-o',out,stream],capture_output=True,check=True)
        decoded = digest(out)
        diagnostics = run.stderr
    if b'warning' in diagnostics.lower() or decoded != score['decoded_visible_sha256']:
        raise ValueError('Continuous AVM decode differs from the verified model')
    report = dict(frames=count,key_indices=keys,timed=args.timed,refreshes_checked=len(keys)-1,
                  ivf_sha256=digest(stream),decoded_visible_sha256=decoded,
                  reference_sha256=digest(source),decoder_sha256=digest(args.avmdec),
                  peak_cycles={k:max(int(r[k]) for r in rows)
                               for k in ('first_cycle','last_cycle','pixel_stalls','fifo_peak')})
    if args.timed:
        report['min_period_cycles'] = min(int(r['period_cycles']) for r in rows)
        report['aborts'] = sum(r['status'] != 'ok' for r in rows)
    (work/'verified.json').write_text(json.dumps(report,indent=2)+'\n')
    print('RTL_AC_AVM_PASS',report,flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('simulator',type=Path)
    parser.add_argument('point',type=Path)
    parser.add_argument('work',type=Path)
    parser.add_argument('--jobs',type=int,default=2)
    parser.add_argument('--hash-only', action='store_true',
                        help='Hash all decoded AVM samples without storing a second I420 file')
    parser.add_argument('--existing', action='store_true',
                        help='Verify a completed continuous simulation in work')
    parser.add_argument('--timed',action='store_true')
    parser.add_argument('--avmdec',type=Path,default=Path(__file__).resolve().parents[1]/'tools/build/bin/avmdec')
    verify(parser.parse_args())
