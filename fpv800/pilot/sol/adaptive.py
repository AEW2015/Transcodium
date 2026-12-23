"""Small causal AQ and vector cost selectors. No clip identity or picture content."""
from collections import deque

class Allocation:
    def __init__(self,name,price=5):
        self.name=name
        self.price=price
        self.lengths=deque(maxlen=16 if name.startswith('edge') else 8)
        self.low=False
    def select(self,key):
        if key:
            self.lengths.clear()
            self.low=False
        n,c=self.name,self.price
        if n.startswith('edge'):
            if not key and self.low and len(self.lengths)>=8 and sum(list(self.lengths)[-8:])>8*2450:self.low=False
            elif not key and not self.low and len(self.lengths)==16 and sum(self.lengths)<16*1800:self.low=True
            return 9 if self.low else 15,c
        if n=='fixed':
            return 15,c
        if n=='key':
            return 9 if key else 15,c
        if n in ('low','under'):
            lo,hi=(2650,2920) if n=='low' else (2850,3090)
            if len(self.lengths)==8:
                if self.low and sum(self.lengths)>8*hi:self.low=False
                elif sum(self.lengths)<8*lo:self.low=True
            return (9 if self.low else 15),c
        if n=='price':
            if len(self.lengths)==8 and sum(self.lengths)>8*3000:c-=1
            return 15,c
        if n=='start':
            return 15,c-1 if len(self.lengths)<8 else c
        raise ValueError(n)
    def accept(self,z):
        self.lengths.append(z)
