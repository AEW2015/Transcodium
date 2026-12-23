"""Read K's committed counter snapshot after an unsplit LPC7_FRAME completion.

The caller owns the existing camera lock and the exclusive live driver fd.
Use only with a reviewed K bitstream, between commands, never across unbind.
No driver reconfiguration, resource writes or second driver opener.
"""
import ctypes as ct
import mmap
import os
from pathlib import Path
import stat
import sys

BDF='0000:07:00.0'
PCI=Path('/sys/bus/pci/devices')/BDF
NODE=Path('/dev')/('lpc7-'+BDF)
NAMES=('generation','prior_beats','write_beats','verify_beats','write_replies',
       'max_first_latency','read_wait','write_wait')

def _check(condition,detail):
    if not condition:
        raise ValueError(detail)

def _sample(word,fid,previous_generation):
    # The BAR completer accepts one aligned DWORD with all lanes enabled.
    # Other images can have read side effects. Check the signature first.
    _check(word(0)==0x3743504c and word(9)==16,'wrong LPC7 signature')
    _check(word(1)==2 and word(14)==0,'LPC7 completion missing or reset active')
    _check((word(12) | word(13)<<32)==fid,'different completed frame')
    data={name:word(32+i) for i,name in enumerate(NAMES)}
    _check(word(32)==data['generation'] and word(1)==2,'unstable snapshot')
    _check((word(12) | word(13)<<32)==fid,'superseded command')
    _check(0<=fid<1<<62 and ((fid>>56)&31 in (0,1,2,3,4,8,9,16,17,24,25)),'unsupported K frame ID')
    count=(8160,15232,18360,32640,69360)[(fid>>56)&7]
    _check(data['prior_beats']==(0 if fid&(1<<61) else count),'unexpected prediction volume')
    _check(data['write_beats']==count==data['verify_beats'],'incomplete replacement')
    _check(data['write_replies']==(count+63)//64,'unexpected AXI response count')
    _check(data['max_first_latency']<32768,'invalid read latency')
    if previous_generation is not None:
        _check(data['generation']==(previous_generation+1)&0xffffffff,'skipped or stale generation')
    return data

def _mapped_sample(resource,fid,previous_generation):
    _check(sys.byteorder=='little' and os.uname().machine=='x86_64','requires local little-endian x86-64 host')
    # Use individual native aligned 32-bit atomic loads. Bulk reads could
    # issue multibeat PCIe requests unsupported by this BAR.
    atomic=ct.CDLL('libatomic.so.1').__atomic_load_4
    atomic.argtypes=[ct.c_void_p,ct.c_int]
    atomic.restype=ct.c_uint32
    libc=ct.CDLL(None,use_errno=True)
    libc.mmap.argtypes=[ct.c_void_p,ct.c_size_t,ct.c_int,ct.c_int,ct.c_int,ct.c_long]
    libc.mmap.restype=ct.c_void_p
    libc.munmap.argtypes=[ct.c_void_p,ct.c_size_t]
    libc.munmap.restype=ct.c_int
    fd=os.open(resource,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
    try:
        _check(os.fstat(fd).st_size==4096,'unexpected BAR size')
        base=libc.mmap(None,4096,mmap.PROT_READ,mmap.MAP_SHARED,fd,0)
        if base==ct.c_void_p(-1).value:
            err=ct.get_errno()
            raise OSError(err,os.strerror(err),resource)
        try:
            return _sample(lambda i:atomic(base+i*4,2),fid,previous_generation)
        finally:
            libc.munmap(base,4096)
    finally:
        os.close(fd)

def snapshot(fd,completed,previous_generation=None):
    """Pass the open driver descriptor and its completed lpc7.Upper."""
    info=os.fstat(fd)
    _check(stat.S_ISCHR(info.st_mode) and os.path.samestat(info,NODE.lstat()),'need exclusive LPC7 fd')
    _check((PCI/'driver').resolve(strict=True).name=='lpc7','unexpected bound driver')
    _check(completed.c2h_words==131072 and len(completed.envelope)==524288,'not a full unsplit request')
    return _mapped_sample(PCI/'resource0',completed.frame_id,previous_generation)
