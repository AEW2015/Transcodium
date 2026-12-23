"""Release complete AV1 packets only when the last second has room. Times are monotonic ns."""
import collections,time
class PayloadCap:
    def __init__(self,clock=time.monotonic_ns,sleep=time.sleep):
        self.clock=clock
        self.sleep=sleep
        self.due=collections.deque()
        self.count=0
    def admit(self,n):
        if not 0<n<=100000:raise ValueError(n)
        while True:
            now=self.clock()
            while self.due and self.due[0][0]<=now:
                self.count-=self.due.popleft()[1]
            if self.count+n<=100000:
                self.due.append((now+10**9,n))
                self.count+=n
                return now
            self.sleep((self.due[0][0]-now)/1e9)
if __name__=='__main__':
    import random,bisect,math
    rng=random.Random(71238)
    class Fake:
        t=0
        def sleep(self,x):self.t+=math.ceil(x*1e9)
    clock=Fake()
    cap=PayloadCap(lambda:clock.t,clock.sleep)
    times=[];sizes=[]
    for i in range(10000):
        clock.t=max(clock.t,i*10**9//30+rng.randint(-2000000,2000000))
        begin=clock.t
        z=rng.randint(3020,3540)
        sent=cap.admit(z)
        j=bisect.bisect_right(times,sent-10**9)
        assert sum(sizes[j:])+z<=100000 and sent>=begin
        if sent>begin:
            k=bisect.bisect_right(times,sent-10**9-2)
            assert sum(sizes[k:])+z>100000
        times.append(sent);sizes.append(z)
    print('PASS',len(sizes),'packets')
