"""Locate differences in repeated physical runs using per-picture reference checks."""
from shared import *
from statistics import mean
from duel import report as rep
rep.OUT=OUT

def load(name):
    files=sorted((N/'records').glob(name+'-*-full/*/*'))
    assert [p.name for p in files]==list(PICS)
    for f in files:
        for path,h in read(f/'verified.json').items():assert digest(f/path)==h
        yield f.name,read(f/'encode.json'),read(f/'scores.json'),list(csv.DictReader((f/'stream.csv').open()))

def compare(first,second):
    b=[];q=[];deadline=[];per=[]
    for left,right in zip(load(first),load(second),strict=True):
        i,m,t,rr=left
        j,n,u,ss=right
        assert i==j
        assert all(m[k]==n[k] for k in ('arch','entry','native_sha256','submitted_sha256','image','keys'))
        previous=True
        counts=dict(keys=0,key_changes=0,inter_starts=0,inter_same_prior=0,inter_rejoins=0,inter_changed_prior=0)
        for r,s in zip(rr,ss,strict=True):
            assert all(r[k]==s[k] for k in ('frame_id','key','gain','q'))
            same=r['last_check128']==s['last_check128']
            b.append(abs(int(r['bytes'])-int(s['bytes'])))
            if int(r['key']):
                if m['arch']=='H':assert int(r['prior_beats'])==int(s['prior_beats'])==0
                counts['keys']+=1
                counts['key_changes']+=int(not same)
            elif previous:
                counts['inter_same_prior']+=1
                counts['inter_starts']+=int(not same)
            else:
                counts['inter_changed_prior']+=1
                counts['inter_rejoins']+=int(same)
            previous=same
        q.append(mean(u['held_vmaf'])-mean(t['held_vmaf']))
        deadline.append(mean(u['d50_vmaf'])-mean(t['d50_vmaf']))
        per.append(counts)
    assert len(b)==14850 and len(per)==16
    result=dict(first=first,second=second,pictures=len(b),length_changes=sum(z>0 for z in b),
                abs_bytes=mean(b),delta_held=mean(q),delta_d50=mean(deadline),
                **{k:sum(row[k] for row in per) for k in per[0]})
    assert result['keys']==184
    return result

if __name__=='__main__':
    runs=[('finalH','pilotH'),('splitH','pilotH'),('guardF','equalF'),('guardH','equalH')]
    rows=[compare(*pair) for pair in runs if not sys.argv[1:] or pair[1] in sys.argv[1:]]
    for r in rows:print(r)
    rep.write('repeat',rows)
