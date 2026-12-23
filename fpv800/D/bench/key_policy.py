"""Choose keys in coded-picture order. Boolean events must come from the caller."""
class KeyPolicy:
    def __init__(self,period=30):
        if type(period) is not int or period<1:raise ValueError('key period')
        self.period=period
        self.invalidate()
    def invalidate(self):
        self.last=None
        self.geometry=None
        self.count=0
    def select(self,geometry,*,scene_cut=False,request=False):
        return (self.last is None or geometry!=self.geometry or bool(scene_cut) or bool(request)
                or self.count-self.last>=self.period)
    def accept(self,geometry,key):
        if self.select(geometry) and not key:raise ValueError('key needed before inter')
        if key:self.last=self.count
        self.geometry=geometry
        self.count+=1

def profile(group,rate):
    return KeyPolicy({'boardD-key1':1,'boardD-key6':6,'boardD-key15':15}.get(group,rate))

def events(group,number):
    # Controlled stimuli. No implicit radio feedback or automatic cut detection.
    return dict(scene_cut=group=='boardD-cut' and number==45,
                request=group=='boardD-repair' and number==11)
if __name__=='__main__':
    for name,expected in [('boardD-key1',list(range(30))),('boardD-key6',[0,6,12,18,24]),
                         ('boardD-key15',[0,15]),('boardD',[0]),('boardD-repair',[0,11]),
                         ('boardD-cut',[0,30,45,75])]:
        q=profile(name,30);ids=[]
        for j in range(90 if name=='boardD-cut' else 30):
            k=q.select((854,480),**events(name,j))
            if k:ids.append(j)
            q.accept((854,480),k)
        assert ids==expected
        assert q.select((640,360))
        q.invalidate()
        assert q.select((854,480))
        print(name,ids)
