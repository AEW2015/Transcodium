"""Independent LAST validation using reconstructed AV1 pixels, including padding."""
import hashlib,types
from F.verify import check_last as base
from next.terra.strips import Strips

def validate(stream,w,h,checks,ff,reference):
    fn=base.decode
    decode=types.FunctionType(fn.__code__,{**fn.__globals__,'Repack':Strips},fn.__name__,fn.__defaults__)
    hashes=[decode(stream,w,h,checks,codec,ff,reference) for codec in base.CODECS]
    assert len(set(hashes))==1
    cw,ch=(w+63)//64*64,(h+63)//64*64
    return dict(pictures=len(checks),coded_width=cw,coded_height=ch,
                last_bytes=len(checks)*cw*ch//256*272,decoded_sha256=hashes[0][0],
                frame_record_hashes_sha256=hashes[0][1],obu_sha256=hashlib.sha256(stream.read_bytes()).hexdigest())
