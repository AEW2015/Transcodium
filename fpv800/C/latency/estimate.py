"""Static estimates and observed board medians. No RTL runs or device access."""
from csv import DictReader, DictWriter
from hashlib import sha256
from pathlib import Path
from statistics import median
import json

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
E=ROOT/'evidence'
TICK_MS=4e-6
DW=783360
RETURN=4096
DEPTH=16
FIFO=1024


def read(group,arch,profile,idx):
    directory=E/group/f"{arch}-{profile}"/idx
    meta=json.loads((directory/"encode.json").read_text())
    path=directory/"stream.csv"
    assert sha256(path.read_bytes()).hexdigest()==meta["trace_sha256"]
    with path.open() as f:
        rows=list(DictReader(f))
    assert len(rows)==len(meta['source_frames'])
    return rows,meta['native_sha256']


def stall(core_cycles,blocks,pad):
    # Last possible ring-full interval ends when block N-16 retires.
    retire=96*4+(blocks-DEPTH)*core_cycles*3/blocks
    admitted=((blocks-1)*(96+pad)+FIFO)*4
    return max(0,retire-admitted)


def summarize(h,rate,part,refined=False):
    blocks=960 if h==360 else 1792
    payload=blocks*272
    profile=f'{h}p{rate}'
    frames=[]
    for i in range(1,17):
        idx=f'{i:02d}'
        b,hb=read("board","B",profile,idx)
        c,hc=read("boardC","C",profile,idx)
        s,hs=read("sim" if rate==30 else "alt","B",profile,idx)
        assert hb==hc==hs
        for rb,rc,rs in zip(b,c,s,strict=True):
            assert rb['key']==rc['key']==rs['key'] and rb['frame']==rc['frame']==rs['frame']
            if part!='all' and int(rc['key'])!=(part=='key'):
                continue
            ideal=int(rs['cycles'])
            # The ideal driver returns a row one clock after start. The
            # strip-store RAM path takes three clocks for each of Y, U, V.
            core=ideal+(6*blocks if refined else 0)
            cm,bm=float(rc['dma_ms']),float(rb['dma_ms'])
            stall_ms=stall(core,blocks,0)*TICK_MS
            overlap_ms=payload//128*43*TICK_MS
            # B inter reads cannot cross the prior block commit. Once the
            # first four words are assembled, 16 remaining beats each take
            # four clocks instead of one. Key writes consume two half cycles
            # per beat and still fit the per-record input interval.
            extra=(17 if int(rc['key']) else 48) if refined else 0
            b_interval=3*(core/blocks+extra)
            b_stall=max(0,(blocks-1)*(b_interval-164*4)-FIFO*4)*TICK_MS if refined else 0
            gap=stall_ms+overlap_ms-b_stall
            tx_tail=43*RETURN
            tile=int(rs['tile_bytes'])
            tile_ticks=(2*tile+(tile+7)//8)*3
            base_ms=(DW*4+tx_tail+tile_ticks)*TICK_MS
            rec=dict(B_ms=bm,C_ms=cm,paired_gap_ms=cm-bm,core_cycles=core,
                     core_cycles_per_block=core/blocks,H2C_floor_ms=DW*4*TICK_MS,
                     raw_output_ms=tx_tail*TICK_MS,base_C_ms=base_ms,
                     excess_input_ms=stall_ms,B_overlap_ms=overlap_ms,
                     B_stall_ms=b_stall,gap_estimate_ms=gap,gap_residual_ms=cm-bm-gap,
                     estimated_C_ms=base_ms+stall_ms,C_residual_ms=cm-base_ms-stall_ms,
                     service_B_ms=float(rb['ready_ms']),service_C_ms=float(rc['ready_ms']))
            for pad in (16,24,32,40,48,64,68,80):
                rec[f"recover_{pad}_ms"]=stall_ms-stall(core,blocks,pad)*TICK_MS
            frames.append(rec)
    return dict(height=h,fps=rate,picture=part,n=len(frames),
                **{k:round(median([r[k] for r in frames]),6) for k in frames[0]})


def write(name,refined):
    data=[summarize(h,rate,part,refined) for h in (360,480) for rate in (30,24,20,15) for part in ("all","key","inter")]
    with (HERE/name).open("w") as f:
        writer=DictWriter(f,fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)
    for row in data:
        if row['fps']==30:
            print(row['height'],row['picture'],*(f'{k}={row[k]}' for k in
                    ('B_ms','C_ms','paired_gap_ms','excess_input_ms','B_overlap_ms','B_stall_ms','gap_residual_ms','C_residual_ms')))


if __name__=='__main__':
    write('model.csv',False)
    write('refined.csv',True)
