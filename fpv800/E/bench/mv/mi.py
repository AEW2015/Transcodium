"""Decode Transcodium frame OBUs and query one libaom MI record per coded 16x16.

Closed to other decoder builds. AV1D_GET_MI_INFO returns an internal
MB_MODE_INFO by value. Its layout is build-dependent. See verify.py for
independent fixture checks. Only the public decoder entry points are called.
"""
import csv
import ctypes as ct
import hashlib
import io
import json
import os
from pathlib import Path
import sys

for key in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS'):
    os.environ[key]='1'
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
EVIDENCE = ROOT/'evidence'
sys.path.insert(0,str(ROOT))
from B.encode import packet

PATH = Path('/usr/lib/x86_64-linux-gnu/libaom.so.3.13.1')
LIB_SHA = '92d8b38ea0b9d0c545ce1653e371bc21f11e804dac3727f095785cccab05b9eb'
AOM_DECODER_ABI_VERSION = 22
AV1D_GET_MI_INFO = 295
RECORD = 176
SHAPES = ((640,360),(854,480),(960,540))
# 16-luma-sample steps, in the exact F selector tie-breaking order.
VECTORS = ((0,0),(0,-1),(0,1),(-1,0),(1,0),(-1,-1),(-1,1),(1,-1),(1,1))


def require(condition,reason):
    if not condition:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def filehash(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def library():
    require(sys.byteorder=='little' and os.uname().machine=='x86_64','unsupported machine')
    require(filehash(PATH)==LIB_SHA,'libaom build mismatch, review the MI ABI before using it')
    lib=ct.CDLL(str(PATH))
    P,I=ct.c_void_p,ct.c_int
    def declare(name,ret,*args):
        fun=getattr(lib,'aom_codec_'+name)
        fun.restype=ret
        fun.argtypes=list(args)
    declare('version',I)
    declare('av1_dx',P)
    declare('dec_init_ver',I,P,P,P,ct.c_long,I)
    declare('decode',I,P,ct.c_char_p,ct.c_size_t,P)
    declare('get_frame',P,P,ct.POINTER(P))
    declare('control',I,P,I,I,I,P)
    declare('error',ct.c_char_p,P)
    declare('destroy',I,P)
    require(lib.aom_codec_version()==0x030d01,'unexpected libaom version')
    return lib


class Decoder:
    def __init__(self,lib,w,h):
        require((w,h) in SHAPES,'unsupported geometry')
        self.lib=lib
        self.cols=4*((w+63)//64)
        self.rows=4*((h+63)//64)
        self.ctx=(ct.c_uint64*32)()
        self.info=np.empty((self.rows,self.cols,RECORD),np.uint8)
        # Addresses are kept local to this fixed-size raster, indexed by
        # 4x4 luma mode-info coordinates. Only top-left records are queried.
        self.calls=[(self.ctx,AV1D_GET_MI_INFO,4*y,4*x,
                     self.info.ctypes.data+RECORD*(y*self.cols+x))
                    for y in range(self.rows) for x in range(self.cols)]

    def __enter__(self):
        self.check(self.lib.aom_codec_dec_init_ver(self.ctx,self.lib.aom_codec_av1_dx(),
                                                   None,0,AOM_DECODER_ABI_VERSION))
        return self

    def __exit__(self,*exc):
        self.check(self.lib.aom_codec_destroy(self.ctx))

    def check(self,rc):
        if rc:
            raise ValueError(f'libaom error {rc}: {self.lib.aom_codec_error(self.ctx)!r}')

    def receive(self,data):
        """The returned buffer is valid until the next receive."""
        self.check(self.lib.aom_codec_decode(self.ctx,data,len(data),None))
        it=ct.c_void_p()
        require(self.lib.aom_codec_get_frame(self.ctx,ct.byref(it)),'decoder returned no picture')
        control=self.lib.aom_codec_control
        for query in self.calls:
            rc=control(*query)
            if rc:
                self.check(rc)
        require(not self.lib.aom_codec_get_frame(self.ctx,ct.byref(it)),'multiple pictures')
        return self.info


def check_packet(data,w,h,q,key):
    # Rebuild and compare all length, frame and sequence headers using only
    # the actual tile payload. Reject different render or coded geometries.
    p=16 if key else 3
    require(len(data)>p+1,'truncated packet')
    header=len(packet(b'\0',w,h,q,key))-p-2
    start=p+(2 if data[p]&128 else 1)+header
    tile=data[start:]
    require(0<len(tile)<=8192 and packet(tile,w,h,q,key)==data,'unexpected AV1 packet header')


def load(directory):
    meta=json.loads((directory/'encode.json').read_text())
    w,h=meta['width'],meta['height']
    require(meta['arch'] in ('E','F','J','G','H','K') and (w,h) in SHAPES,
            'requires a fixed-block Transcodium LAST stream')
    payload=(directory/'stream.obu').read_bytes()
    table=(directory/'stream.csv').read_bytes()
    require(digest(payload)==meta['obu_sha256'] and digest(table)==meta['trace_sha256'],
            'capture digest mismatch')
    rows=list(csv.DictReader(io.StringIO(table.decode())))
    require(len(rows)==len(meta['source_frames'])>0,'packet count mismatch')
    units=[]
    start=0
    for i,row in enumerate(rows):
        end=start+int(row['bytes'])
        key=int(row['key'])
        require(key in (0,1) and (i!=0 or key) and int(row['frame'])==i and
                (int(row['frame_id'])>>61)==key and int(row['q'])==160,'invalid record')
        check_packet(payload[start:end],w,h,160,key)
        units.append((row,payload[start:end]))
        start=end
    require(start==len(payload),'unconsumed OBU bytes')
    require([i for i,(r,_) in enumerate(units) if int(r['key'])]==meta['keys'],'key schedule')
    return meta,units
