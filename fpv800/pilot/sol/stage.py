"""Reduce 480p30 tile budget on a COPY of either signed 11-position design."""
from pathlib import Path
from hashlib import sha256
import sys

INGRESS={
    '178af9119c61da2d86a8b60576f6a7b3f89bd0fb0cb0199d71f743a98e651092':'F',
    '0ff86b649ef3c5a082fda27a1decdbb181046caf19c86752529b568e0f619e9d':'H',
}
STREAM='87c2e5bfe95caf99f2ebf1c5f3b4c9af1622746813a6cbc5a320f404fbeb2f7e'
def digest(data):
    return sha256(data).hexdigest()
def replace(text,old,new):
    if text.count(old)!=1:raise ValueError(old)
    return text.replace(old,new)
def stage(path):
    """F and H share the P6 controller. Keep 7163 as the AQ mode sentinel."""
    d=Path(path).resolve(strict=True)
    root=Path(__file__).resolve().parents[2]
    if any(d.is_relative_to(root/t) for t in ('F','H','improve')):
        raise ValueError('use a fresh private copy of map_stretch/inputs')
    p,q=d/'ingress_pair.sv',d/'last_stream.sv'
    if p.is_symlink() or q.is_symlink():raise ValueError('no symlinks')
    i,t=p.read_bytes(),q.read_bytes()
    if digest(i) not in INGRESS or digest(t)!=STREAM:raise ValueError('expected signed F/H stretch inputs')
    i=replace(i,b"budget<=16'd3269; step_q12<=16'd7163;",b"budget<=16'd3186; step_q12<=16'd7163;")
    # Remove 83 bytes from the target across 980 visible outer blocks (P6)
    # or 1152 outer blocks (AQ9). Keep center blocks and omitted padding.
    t=replace(t,b"aq_center ? 16'd12288 : 16'd4894;",b"aq_center ? 16'd12288 : 16'd4547;")
    t=replace(t,b"aq_center ? 16'd9216 : 16'd6023;",b"aq_center ? 16'd9216 : 16'd5728;")
    for f,src in ((p,i),(q,t)):
        tmp=f.with_suffix('.pilot')
        with tmp.open('xb') as w:w.write(src)
        tmp.replace(f)
    return {p.name:digest(i),q.name:digest(t)}
if __name__=='__main__':print(stage(sys.argv[1]))
