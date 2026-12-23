"""Place, route, time and generate a bitstream using the measured release settings."""
import os
import shutil
from inputs import SEEDS, sha

def route(opts,a,db,run,verify,note):
    dest=opts.out/a/'route'
    dest.mkdir()
    (dest/db).parent.mkdir(parents=True)
    shutil.copyfile(opts.out/a/'map'/db,dest/db)
    (dest/'seed').write_text(f'{SEEDS[a]}\n')
    def backend(step,ram,commands):
        args=['docker','run','--rm','--pull','never','--network','host','--cpus','2']
        if {0,1,2,3,4,5,8,9,10,11,12,13} <= os.sched_getaffinity(0):
            args+=['--cpuset-cpus','0-5,8-13']
        args+=['--memory',ram,'--memory-swap',ram,'--cap-drop','ALL','--user',f'{os.getuid()}:{os.getgid()}',
               '--entrypoint','/bin/bash','-e','HOME=/tmp','-e','LM_LICENSE_FILE=/opt/lattice/license/license.dat',
               '-v',f'{opts.license_file}:/opt/lattice/license/license.dat:ro','-v',f'{dest}:/work',
               '-w','/work',opts.image,'-ec',
               '''set -o pipefail
export FOUNDRY=/opt/lattice/radiant/2026.1/ispfpga
export PATH="$FOUNDRY/bin/lin64:$PATH"
export LD_LIBRARY_PATH="$FOUNDRY/bin/lin64:$LD_LIBRARY_PATH"
'''+commands,'--',str(SEEDS[a]),str(db)]
        run(args,dest,dest/(step+'.log'))
    note(a,'place, route and three-corner timing with seed',SEEDS[a])
    backend('launch','5g','''
par -w -t "$1" -hos -cores 2 -hsp m "$2" routed.udb >par.log 2>&1
timing -dump_cdc -dump_uncovered -sethld -v 30 -u 30 -endpoints 100000 -nperend 1 \
  -sp 9_High-Performance_1.0V -hsp m -rpt routed.twr routed.udb >timing.log 2>&1
''')
    (dest/'route.status').write_text('0\n')
    verify(opts,a,'timing')
    note(a,'timing passed, running DRC and bit generation')
    backend('finish','6g','''
drc routed.udb 2>&1 | tee drc.log
grep -Fq "drc returned with no errors or warnings" drc.log
bitgen -w routed.udb 2>&1 | tee bitgen.log
test -s routed.bit
''')
    (dest/'SHA256SUMS').write_text(sha(dest/'routed.bit')+'  routed.bit\n')
    verify(opts,a,'final')

