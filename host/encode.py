"""CPAV2 ABI v1. No codec or bitstream generation on host."""
import argparse, fcntl, pathlib, struct, time, zlib
MAGIC = b'CVA2'
SIZE, RESULT = 1150976, 524288
def request(frame, i, stamp, cap=None):
    if cap is not None and not 9975 <= cap <= 10500:
        raise ValueError('invalid 30-frame byte cap')
    control = 0x34010000 + cap if cap is not None and i % 30 == 0 else 1
    header = struct.pack('<4sIQQII', MAGIC, len(frame), i, stamp, zlib.crc32(frame), control)
    if len(frame) not in (115200,345600):
        raise ValueError('invalid plane sizes')
    return (header+frame).ljust(SIZE,b'\0')

def extract(result, frame, i, stamp):
    if len(result)!=RESULT: raise ValueError('short DMA transfer')
    magic,version,key,length,seq,pts,w,h,crc=struct.unpack_from('<4sBBHQQHHI',result)
    end=32+((length+7)&~7)
    if (magic,version,seq,pts,crc)!=(MAGIC,1,i,stamp,zlib.crc32(frame)) or key>1 or (not i and not key):
        raise ValueError('invalid frame or sequence')
    if (w,h) not in ((320,240),(640,360)) or w*h*3//2!=len(frame) or not length:
        raise ValueError('invalid geometry or size')
    payload=result[32:32+length]
    checksum,cycles=struct.unpack_from('<II',result,end)
    if checksum!=zlib.crc32(payload) or any(result[32+length:end]) or result.count(b'\0',end+8,RESULT-16)!=RESULT-16-(end+8):
        raise ValueError('bad payload checksum or padding')
    if result[-16:]!=struct.pack('<4sI8x',b'CPR7',end+8): raise ValueError('bad fence trailer')
    return payload,cycles,key

def main():
    import ctypes as c
    p=argparse.ArgumentParser()
    p.add_argument('device')
    p.add_argument('raw',type=pathlib.Path)
    p.add_argument('output',type=pathlib.Path)
    p.add_argument('--width',type=int,choices=[320,640],default=320)
    p.add_argument('--cap',type=int,help='Guard only, native bytes per 30 pictures (9975 to 10500)')
    a=p.parse_args()
    if a.cap is not None and (a.width!=320 or not 9975<=a.cap<=10500):
        p.error('--cap requires Guard, 320x240, 9975 to 10500 bytes')
    n=115200 if a.width==320 else 345600
    if not a.raw.stat().st_size or a.raw.stat().st_size%n: raise ValueError('partial input')
    with a.raw.open('rb') as src, open(a.device,'r+b',buffering=0) as dev, a.output.open('xb') as out:
        fcntl.ioctl(dev,0x5648)
        for i in range(a.raw.stat().st_size//n):
            frame=src.read(n)
            stamp=time.monotonic_ns()
            buf=c.create_string_buffer(request(frame,i,stamp,a.cap),SIZE)
            dst=c.create_string_buffer(RESULT)
            arg=bytearray(struct.pack('<QQQ24x',c.addressof(buf),c.addressof(dst),i))
            fcntl.ioctl(dev,0xc0305647,arg,True)
            payload,cycles,key=extract(dst.raw,frame,i,stamp)
            out.write(payload)
            print(i,len(payload),cycles,key,time.monotonic_ns()-stamp)
if __name__=='__main__': main()
