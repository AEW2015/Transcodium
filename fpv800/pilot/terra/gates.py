"""Count observed changed luma pixels versus control after all clipping and rounding."""
import csv,hashlib
import numpy as np
from validate_filter import Prep,native,Y
from report import load,R

def measure(scene):
    controls=[Prep(k) for k in 'ej']
    checks=[hashlib.sha256(),hashlib.sha256()]
    n=60
    up=down=inc=dec=0
    for raw in native(scene,n):
        y=np.frombuffer(raw,dtype=np.uint8,count=Y).astype(np.int16)
        diff=[]
        for prep,h in zip(controls,checks):
            buff=prep.apply(raw)
            h.update(buff)
            assert buff[Y:]==raw[Y:]
            diff.append(abs(prep.out[:Y]-y))
        delta=diff[1]-diff[0]
        up+=np.count_nonzero(delta>0)
        down+=np.count_nonzero(delta<0)
        inc+=int(np.maximum(delta,0).sum())
        dec+=int(np.maximum(-delta,0).sum())
    for k,h in zip('ej',checks):
        m=load(R/f'H11-{k}-{scene}-{n}'/'encode.json')
        assert h.hexdigest()==m['conditioned']
    return dict(scene=scene,pictures=n,pixels=n*Y,increased=up,suppressed=down,
                stronger_fraction=up/(n*Y),weaker_fraction=down/(n*Y),
                raised_by=inc,lowered_by=dec,mean_delta_magnitude=(inc-dec)/(n*Y))
if __name__=='__main__':
    assert __debug__
    rows=[measure(scene)for scene in ('01','02')]
    with (R/'gates.csv').open('w')as f:
        w=csv.DictWriter(f,fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
    print((R/'gates.csv').read_text())
