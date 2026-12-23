"""Retire calibration streams only after the receiver screen is finished."""
from measure import *
if __name__=='__main__':
    assert __debug__
    for prefix in sys.argv[1:]:
        cfg=config(prefix)
        assert not cfg['complete']
        for label,i,n,live in trials(cfg):
            rel=folder(cfg,label,i)
            if (TMP/rel).exists():
                assert label in ('g001c5q15k90a','g001c5q15k60j') and not live
                retire(TMP/rel,N/'records'/rel)
                print('removed calibration stream',rel)
