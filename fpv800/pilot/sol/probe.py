from measure import trial
from concurrent.futures import ThreadPoolExecutor
import sys
def process(q):
    p=trial(q)
    d=p['stats']
    print(p['scene'],p['cost'],p['boost'],d['vmaf'],d['neg'],d['float_ssim'],d['kbps'],d['max_bytes'],d['max_window'],*(sum(x[k] for x in p['windows']) for k in ('track_ref','track_match','track_found')),flush=True)
if __name__=='__main__':
    cases=[tuple(map(int,v.split(':'))) for v in sys.argv[2:]]
    jobs=[(scene,11,c,90,60,f'edge{z}') for c,z in cases for scene in ('01','02')]
    with ThreadPoolExecutor(int(sys.argv[1])) as pool:
        list(pool.map(process,jobs))
