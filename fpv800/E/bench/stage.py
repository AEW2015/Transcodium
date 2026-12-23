"""Prepare an independent capture directory using the proven D host transaction path."""
import sys,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
def stage(a):
    assert a in ['E','F','G','H','J','K']
    base=ROOT/a
    (base/'bench').mkdir(exist_ok=True)
    shutil.copyfile(ROOT/'E/refresh/policy.py',base/'bench/key_policy.py')
    for fname in ('paired_submit.py','paired_test.py','paired_session.sh','paired_capture.py'):
        s=(ROOT/'D/build'/fname).read_text()
        s=s.replace('from D.build',f'from {a}.build').replace('from D.verify',f'from {a}.verify').replace('from D import lpc7d',f'from {a} import lpc7{a.lower()}')
        s=s.replace('D/build/paired_',a+'/build/paired_').replace("C/'fast/","C.parent/'D/fast/").replace("str(p.relative_to(C))","str(p.relative_to(C.parent))")
        s=s.replace('1:?D','1:?'+a).replace('arch == D','arch == '+a)
        if fname=='paired_capture.py':
            s=s.replace('on-chip LAST trials. A matching C','LAST trials. A matching '+a)
            s=s.replace("f'D-","f'"+a+"-").replace("arch='D'","arch='"+a+"'").replace('boardC-full','boardD-full')
            b=s.index('    for g in (')
            e=s.index('def input_record',b)
            s=s[:b]+'''    yield Trial('boardD-cut','01',480,30,90)
    for idx in list(SCENES)[:-1]:
        yield Trial('boardD-repair',idx,480)
    if full:
        for r in SUITE:
            yield Trial('boardD-full',r['id'],480,30,int(r['frames']))

def variants():
    for v in (1,5,9,17,129,131,135,255):
        for idx in list(SCENES)[:-1]:yield Trial(f'boardD-mv{v}',idx,480)

from D.bench.key_policy import KeyPolicy

'''+s[e:]
            s=s.replace('cadence=profile(t.group,rate)',"""cadence=KeyPolicy(period=rate,auto_cut=t.group=='boardD-cut')
    gain=int(t.group.split('-mv')[1]) if '-mv' in t.group else 0
    assert not gain or mod.__name__.split('.')[0] in ('F','H')""")
            s=s.replace('key=cadence.select((w,h),**events(t.group,j))',"""if t.group=='boardD-repair':
            if j in (11,13):assert cadence.notify_loss(j-2)
            if j in (2,16):assert cadence.acknowledge(j-2)
        key=cadence.select((w,h),raw)""").replace('mod.frame_id((number','mod.frame_id((gain<<48)|(number')
            s=s.replace("stats['keys']=", "stats['gain_code']=gain\n    stats['keys']=")
            s=s.replace('if t.n==90:start=405',"""if t.n==90:start=405
            if t.group=='boardD-full':start=0""")
            s=s.replace("    if t.live:\n        wall=","""    if t.group=='boardD-repair':assert stats['keys']==[0,11,14]
    if t.group=='boardD-cut':assert stats['keys']==[0,30,45,75]
    if t.live:
        wall=""")
            s=s.replace("    a=ap.parse_args()", """    ap.add_argument('--variants',action='store_true')
    ap.add_argument('--only-full',action='store_true')
    a=ap.parse_args()""").replace('    run=list(trials(a.full))',"""    run=list(trials(a.full or a.only_full))
    assert not a.only_full or not a.variants
    if a.only_full:run=run[-len(SUITE):]
    if a.variants:run.extend(variants())""").replace('assert len(run)==134',"""assert len(run)==(16 if a.only_full else 86+16*a.full+128*a.variants)""")
            s=s.replace("assert sha(ROOT/'D'/f)","assert sha(ROOT/f)").replace("ROOT/'D/bench/key_policy.py'","ROOT/'"+a+"/bench/key_policy.py'").replace("ROOT/'D/results/paired-test.json'","ROOT/'"+a+"/results/paired-test.json'").replace('boardD','board'+a).replace('from D.bench.key_policy',f'from {a}.bench.key_policy').replace('29,700','14,850')
        (base/'build'/fname).write_text(s)
    p=base/'verify/check_last.py'
    s=p.read_text()
    s=s.replace('            require(key==int(i%fps==0),',"""            group=directory.parent.parent.name
            schedule=[0,11,14] if group.endswith('-repair') else [0,30,45,75] if group.endswith('-cut') else range(0,len(rows),fps)
            require(key==int(i in schedule),""")
    s=s.replace('            require(fid==((profile<<56)|','''            code=int(group.split('-mv')[1]) if '-mv' in group else 0
            require(meta.get("gain_code",0)==code,"motion setting mismatch")
            require(fid==((profile<<56)|(code<<48)|''')
    p.write_text(s)
if __name__=='__main__':stage(sys.argv[1])
