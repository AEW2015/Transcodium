"""Keep gain modest, tune taper using only F training samples."""
from sweep import *
CANDIDATES.clear()
CANDIDATES.update({
    'clean8':(2,30,14,1,48,1,8,20),
    'clean9':(2,30,14,1,48,1,9,20),
    'thin':(3,30,14,1,48,1,9,20),
    'thin10':(3,30,14,1,48,1,10,20),
    'thin11':(3,28,14,1,48,1,11,20),
    'mild':(4,30,11,1,48,1,9,20),
    'mild10':(4,28,12,1,48,1,10,20),
    'mild12':(4,28,12,1,48,1,12,20),
    'modest':(4,32,14,1,48,1,10,20),
    'mild16':(4,32,14,1,48,1,10,16),
    'steep':(4,34,14,6,48,1,10,20),
    'steep12':(4,34,14,6,48,1,12,20),
    'tight':(4,26,14,2,48,1,9,16),
    'radius6':(6,28,12,2,48,1,10,16),
})
for d in sys.argv[1:]:run(Path(d),[9,78,147,216],list(CANDIDATES),2,False,Path('balance'))
