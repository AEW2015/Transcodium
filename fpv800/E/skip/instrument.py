"""Produce a test-only driver from the established LAST core harness."""
from pathlib import Path
from stage import sub

d=Path('../../B/driver.cpp').read_text()
d=sub(d,'using Bytes=', '#include "monitor.hpp"\nusing Bytes=')
d=sub(d,'    Vfpv_last d;', '''    const char *path=getenv("E_TRACE");
    FILE *trace=path?fopen(path,"wb"):nullptr;
    if(path && !trace) return 10;
    Vfpv_last d;''')
d=sub(d,'        bool rd_hold=false;', '''        SkipMonitor monitor(trace,cw,ch);
        bool rd_hold=false;''')
d=sub(d,'            if (d.start)', '''            monitor.tick(d);
            if (d.start)''')
d=sub(d,'        previous.swap(current);', '''        monitor.finish(frame);
        previous.swap(current);''')
d=sub(d,'    d.final();', '''    d.final();
    if(trace && fclose(trace)) return 11;''')
Path('build/driver.cpp').write_text(d)
