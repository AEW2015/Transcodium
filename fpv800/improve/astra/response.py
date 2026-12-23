"""Private source diffs for synchronous LPC7 results with an independently owned output buffer."""
from stage import *
EXPECTED={'F':'cc17eada2dfc139686123e2ad8d6a05de4936cbef324ad412c686a07ccbef9b9',
          'H':'d968370eb75edc6bd5b1dcdd06205593701a21963bc1966ede580a4f270a4fea'}
def original(a):
    b=(ROOT/'again/bench'/f'submit{a}.py').read_bytes()
    if digest(b)!=EXPECTED[a]:raise ValueError('submission source mismatch')
    return b.decode()
def revised(a):
    s=original(a)
    s=edit(s,'        self.output=ct.create_string_buffer(lpc7.ENVELOPE_BYTES)\n','        # Each completion receives its own zero-initialized envelope.\n')
    s=edit(s,'''            ip,op=ct.addressof(payload),ct.addressof(self.output)
            ct.memset(op,0,lpc7.ENVELOPE_BYTES)''','''            output=bytearray(lpc7.ENVELOPE_BYTES)
            ip,op=ct.addressof(payload),ct.addressof(ct.c_char.from_buffer(output))''')
    s=edit(s,'class Direct:', '''from typing import NamedTuple
class Completion(NamedTuple):
    frame_id: int
    dma_ns: int
    envelope: bytearray
    ioctl_start_ns: int
    ioctl_return_ns: int
    c2h_words: int

class Direct:''')
    return edit(s,'lpc7.Upper(fid,dma,self.output.raw,start,stop,end)','Completion(fid,dma,output,start,stop,end)')
if __name__=='__main__':
    for a in EXPECTED:
        name=f'submit{a}.py'
        delta=difflib.unified_diff(original(a).splitlines(True),revised(a).splitlines(True),'a/'+name,'b/'+name)
        (HERE/(name+'.patch')).write_text(''.join(delta))
