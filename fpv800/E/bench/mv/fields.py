"""Derive candidate field positions on this exact library build using known inputs.
Only compares values in the returned MI copied by the public decoder control.
"""
from mi import library, Decoder, load, VECTORS, EVIDENCE, np, json, RECORD, require
from reference import known_skips,known_vectors


class Bits:
    def __init__(self):
        self.same=np.full((2,RECORD),255,np.uint8)
        self.different=np.zeros((2,RECORD),np.uint8)
        self.count=[0,0]

    def compare(self,records,target):
        for value in (0,1):
            examples=records[target==value]
            if len(examples):
                self.count[value]+=len(examples)
                self.same[value]&=np.bitwise_and.reduce(examples,axis=0)
                self.different[value]|=np.bitwise_or.reduce(examples,axis=0)

    def positions(self):
        pins=self.same[1]&(~self.different[0])
        return dict(count=self.count,offset_to_mask={int(x):int(pins[x]) for x in np.flatnonzero(pins)})


def identify():
    lib=library()
    skip,ref=Bits(),Bits()
    for scene,w,h,q,frames in known_skips():
        if scene!='synthetic' or h!=480:continue
        with Decoder(lib,w,h) as dec:
            for data,key,expected in frames:
                info=dec.receive(data)
                skip.compare(info,expected)
                ref.compare(info,np.full_like(expected,not key))
    print('skip',skip.positions(),flush=True)
    moving=Bits()
    mv_candidates=set(range(0,RECORD-3,2))
    modes={1:{},0:{}}
    for arch in ['E','F']:
        directory=EVIDENCE/f'board{arch}/{arch}-480p30/01'
        meta,units=load(directory)
        vectors=np.array(VECTORS,dtype=np.int16)*128
        with Decoder(lib,854,480) as dec:
            for (row,data),(selected,unchanged) in zip(units,known_vectors(directory,meta,units),strict=True):
                records=dec.receive(data)
                key=int(row['key'])
                ref.compare(records,np.full(selected.shape,not key,bool))
                skip.compare(records,unchanged)
                if not key:
                    moving.compare(records,selected>0)
                    expected=vectors[selected]
                    for offset in tuple(mv_candidates):
                        pair=records[:,:,offset:offset+4].view('<i2')
                        if not np.array_equal(expected,pair):
                            mv_candidates.remove(offset)
                for offset in range(32):
                    modes[key].setdefault(offset,set()).update(int(x) for x in np.unique(records[:,:,offset]))
        print(arch,'motion_offsets',sorted(mv_candidates),'skip',skip.positions(),flush=True)
    print('LAST',ref.positions())
    print('moving',moving.positions())
    # Enumerate plausible prediction-mode fields with a small set of values.
    for i in range(32):
        if len(modes[0][i])<=9 and modes[0][i]!=modes[1][i]:
            print(i,'intra',sorted(modes[1][i]),'inter',sorted(modes[0][i]))


if __name__=='__main__':identify()
