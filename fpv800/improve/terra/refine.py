"""Second screen after fixed-strength sweep. Only F training windows."""
from sweep import *
CANDIDATES.clear()
CANDIDATES.update({
    'soft8':(2,38,14,1,48,1,8,20),
    'soft9':(2,42,14,1,48,1,9,20),
    'soft10':(2,48,14,1,48,1,10,20),
    'soft12':(2,56,14,1,48,1,12,24),
    'wide8':(3,32,14,1,48,1,8,16),
    'wide9':(3,40,14,1,48,1,9,16),
    'wide10':(3,44,14,1,48,1,10,20),
    'wide12':(3,52,14,1,48,1,12,20),
    'wide_mild':(3,38,12,2,48,1,9,16),
    'wide_taper':(3,44,13,3,48,1,10,20),
    'long':(4,48,14,1,48,1,10,16),
    'longer':(6,48,14,1,48,1,12,20),
    'smooth':(2,48,16,0,48,1,10,20),
    'smooth2':(2,48,12,2,48,1,10,20),
})
for d in sys.argv[1:]:run(Path(d),[9,78,147,216],list(CANDIDATES),2,False,Path('refined'))
