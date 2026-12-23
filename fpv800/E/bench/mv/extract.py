#!/usr/bin/env python3
"""Count decoded motion, LAST and transform skips in physical AV1 streams.

Run with the notebook Python. Inputs can be evidence groups, profiles,
scene folders or their stream.obu. Writes only beneath mv/results/NAME.
"""
import argparse
import re
from mi import (Decoder, EVIDENCE, HERE, LIB_SHA, PATH, VECTORS, csv, digest,
                filehash, json, library, load, np, Path, require)

# Packed raster bits. With this single-reference syntax, zero denotes
# a keyframe DC block. The motion index is separate from transform skip.
SKIP=16
LAST=32
NEW=64
OFFSETS=np.array(VECTORS,np.int8)
INDEX=np.empty((3,3),np.uint8)
for i,(dy,dx) in enumerate(VECTORS):
    INDEX[dy+1,dx+1]=i


def field(info,key):
    """Checked offsets for the pinned MB_MODE_INFO, not a general libaom ABI."""
    mode=info[...,2]
    last=info[...,16]
    skipped=info[...,144]&1
    require(np.all(info[...,0]==6),'expected BLOCK_16X16')
    require(np.all(info[...,17]==255),'unexpected compound reference')
    require(np.all(last==(0 if key else 1)),'expected INTRA on keys and LAST otherwise')
    if key:
        require(not mode.any() and not skipped.any(),'expected DC and no skip on keys')
        return np.zeros(last.shape,np.uint8)
    # int_mv.mv[0] is signed (row, col), in eighths of a luma sample.
    mv=info[...,8:12].view('<i2')
    require(np.all((mv==0)|(mv==-128)|(mv==128)),'unexpected motion vector')
    idx=INDEX[1+mv[...,0]//128,1+mv[...,1]//128]
    require(np.all(((mode==15)&(idx==0))|(((mode==13)|(mode==16))&(idx!=0))),
            'expected identity GLOBALMV or nonzero NEARESTMV/NEWMV')
    return idx|(skipped*SKIP)|(last*LAST)|((mode==16).astype(np.uint8)*NEW)


def metrics(codes,w,h):
    """All coded blocks and the subset intersecting the render rectangle."""
    moving=(codes&15)!=0
    skipped=(codes&SKIP)!=0
    last=(codes&LAST)!=0
    newmv=(codes&NEW)!=0
    visible=np.s_[:(h+15)//16,:(w+15)//16]
    count=lambda x:int(np.count_nonzero(x))
    return dict(blocks=codes.size,key_blocks=count(~last),last_blocks=count(last),
                zero_mv_blocks=count(last&~moving),nonzero_mv_blocks=count(moving),
                newmv_blocks=count(newmv),nearestmv_blocks=count(moving&~newmv),
                skip_blocks=count(skipped),nonzero_mv_skip_blocks=count(moving&skipped),
                visible_blocks=codes[visible].size,visible_last_blocks=count(last[visible]),
                visible_skip_blocks=count(skipped[visible]),
                visible_nonzero_mv_blocks=count(moving[visible]))


def scenes(arg):
    p=Path(arg)
    if not p.exists():
        p=EVIDENCE/arg
    p=p.resolve()
    if p.name=='stream.obu':p=p.parent
    require(p.is_relative_to(EVIDENCE) and p.is_dir(),f'expected a capture folder: {p}')
    group=p.relative_to(EVIDENCE).parts[0]
    require(group.startswith(('boardE','boardF','boardJ','boardG','boardH','boardK')),
            f'unexpected physical group {group}')
    found=sorted(f.parent for pattern in ('encode.json','*/encode.json','*/*/encode.json')
                 for f in p.glob(pattern))
    require(found,f'no completed captures under {p}')
    return found


def extract(lib,folder):
    meta,units=load(folder)
    group,profile,scene=folder.relative_to(EVIDENCE).parts
    w,h=meta['width'],meta['height']
    identity=dict(group=group,arch=meta['arch'],height=h,width=w,scene=scene)
    require(scene==meta['scene'] and profile==f"{meta['arch']}-{h}p{meta['fps']}",
            'wrong evidence path')
    with Decoder(lib,w,h) as dec:
        raster=np.empty((len(units),dec.rows,dec.cols),np.uint8)
        rows=[]
        for i,(row,data) in enumerate(units):
            key=int(row['key'])
            codes=field(dec.receive(data),key)
            require(meta['arch'] in ('F','H') or not (codes&15).any(),'unexpected motion path')
            require(not (codes[(h+15)//16:,:]&15).any() and not (codes[:,(w+15)//16:]&15).any(),
                    'motion in padding')
            raster[i]=codes
            report=metrics(codes,w,h)
            rows.append(dict(**identity,frame=i,source_frame=meta['source_frames'][i],
                             frame_id=row['frame_id'],key=key,**report))
    total={k:sum(x[k] for x in rows) for k in report}
    summary=dict(**identity,frames=len(rows),keys=sum(x['key'] for x in rows),**total,
                 gain_code=meta.get('gain_code',0),image=meta['image'],
                 obu_sha256=meta['obu_sha256'],trace_sha256=meta['trace_sha256'],
                 raster_sha256=digest(raster))
    return summary,rows,raster


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('inputs',nargs='+')
    ap.add_argument('--name',required=True)
    ap.add_argument('--expect',type=int)
    args=ap.parse_args()
    require(re.fullmatch('[a-zA-Z0-9_-]+',args.name),'simple output name required')
    folders=[v for p in args.inputs for v in scenes(p)]
    require(len(folders)==len(set(folders)),'duplicate receipt')
    if args.expect is not None:require(len(folders)==args.expect,'capture count mismatch')
    lib=library()
    out=HERE/'results'/args.name
    out.mkdir(parents=True,exist_ok=True)
    reports=[]
    with (out/'frames.csv').open('w',newline='') as stream:
        writer=None
        for folder in folders:
            summary,rows,grid=extract(lib,folder)
            summary['raster']='_'.join(folder.relative_to(EVIDENCE).parts)+'.npz'
            np.savez_compressed(out/summary['raster'],codes=grid)
            reports.append(summary)
            if writer is None:
                writer=csv.DictWriter(stream,fieldnames=rows[0])
                writer.writeheader()
            writer.writerows(rows)
            print(folder.relative_to(EVIDENCE),len(rows),'frames,',
                  summary['nonzero_mv_blocks'],'moving,',summary['skip_blocks'],'skips',flush=True)
    with (out/'scenes.csv').open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=reports[0])
        writer.writeheader()
        writer.writerows(reports)
    info=dict(status='PASS',decoder=str(PATH),decoder_sha256=LIB_SHA,
              scripts={name:filehash(HERE/name) for name in ('mi.py','extract.py')},
              csv_sha256={name:filehash(out/name) for name in ('frames.csv','scenes.csv')},
              counts={k:sum(r[k] for r in reports) for k in reports[0]
                      if k in ('blocks','frames','keys') or k.endswith('_blocks')},
              raster='uint8 coded [frame, block_y, block_x], each block is 16x16 luma',
              bits=dict(skip=SKIP,last=LAST,newmv=NEW,vector_mask=15),
              offsets_dy_dx_pixels=(16*OFFSETS).tolist(),scenes=len(reports))
    (out/'manifest.json').write_text(json.dumps(info,indent=2)+'\n')


if __name__=='__main__':main()
