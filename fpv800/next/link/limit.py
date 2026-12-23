"""Emit an available prefix immediately. Charge all bytes until one second after the tail."""
import collections,time
class PayloadCap:
    def __init__(self,clock=time.monotonic_ns,sleep=time.sleep):
        self.clock=clock
        self.sleep=sleep
        self.due=collections.deque()
        self.count=0
    def emit(self,packet,write):
        n=len(packet)
        if not 0<n<=100000:raise ValueError(n)
        t=self.clock()
        while self.due and self.due[0][0]<=t:
            self.count-=self.due.popleft()[1]
        head=min(n,100000-self.count)
        if head==n:
            self.due.append((t+10**9,n))
            self.count+=n
            write(packet)
            return t,0,t
        if head:write(packet[:head])
        finish=self.admit(n)
        write(packet[head:])
        return t,head,finish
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
    cap=PayloadCap(lambda:clock.t,clock.sleep)
    times=[];sizes=[];complete=[];bursts=[];pieces=0
    def sink(x):
        times.append(clock.t)
        sizes.append(len(x))
        bursts.append(x)
        assert sum(sizes[bisect.bisect_right(times,clock.t-10**9):])<=100000
    for i in range(10000):
        clock.t+=rng.randint(27,35)*10**6
        msg=bytes([i%255])*rng.randint(3100,3370)
        bursts.clear()
        start,n,finish=cap.emit(msg,sink)
        pieces+=int(n>0)
        assert b''.join(bursts)==msg and times[-1]==finish
        complete.append((finish,len(msg)))
        assert sum(z for t,z in complete[-40:] if finish-t<10**9)<=100000
    print('PASS',pieces,'split admissions')
