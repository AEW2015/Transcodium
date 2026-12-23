"""Optional early task checks for completed grades. The main offline run handles the tail."""
import time
from scorecard import *
from concurrent.futures import ProcessPoolExecutor
def main():
    with ProcessPoolExecutor(2,mp_context=mp.get_context('spawn')) as pool:
        while True:
            complete=sorted(f.parent for f in E.glob('duel*-full/*/*/quality.json'))
            if len(complete)>=86 or 'PASS' in (HERE/'logs/score.log').read_text():return
            available=[d for d in complete if not (d/'windows.json').exists()]
            if not available:
                time.sleep(10)
                continue
            for result in pool.map(taskscan,available[:2]):print(result,flush=True)
if __name__=='__main__':main()
