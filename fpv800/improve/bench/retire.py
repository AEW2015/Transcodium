"""Remove short-lived calibration packets from private RAM after checking the archived results."""
from measure import *
assert __debug__
for prefix in sys.argv[1:]:
    assert prefix in ('tuneF','tuneH')
    for i in ('01','02','03'):
        sub=folder(config(prefix),'g001c5q15e',i)
        retire(TMP/sub,N/'records'/sub)
        print('retired',sub)
