"""Deterministic moving corridor. No downloaded clips needed."""
import sys
def frames():
    for f in range(30):
        y=bytearray()
        for j in range(240):
            for i in range(320):
                u=i-160+(f*3-45)
                v=j-120+(f%6-3)
                r=max(abs(u)*3//4,abs(v))
                t=(r+128-f*2)%64
                y.append(202 if t<5 else 64+((abs(u)+abs(v))>>3)%48)
        yield y+bytes([110+f%12])*19200+bytes([145-f%9])*19200
if __name__=='__main__':
    for frame in frames():sys.stdout.buffer.write(frame)
