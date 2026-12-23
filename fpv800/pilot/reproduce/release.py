"""Create a byte-reproducible copy only after strict parity with the qualified build."""
import json
from pathlib import Path
from inputs import check, golden
from verify import REFERENCE, bit_signature, compare_bit, digest

def compare(folder,a):
    audit=json.loads((folder/'final-audit.json').read_text())
    check(audit['status']=='PASS' and audit['arch']==a and audit['stage']=='bitgen', 'missing signoff')
    ref=json.loads(REFERENCE.read_text())[a]['bit']
    info=compare_bit(bit_signature(folder/'route'),ref)
    check(info==audit['bit'],'bitstream changed after signoff')
    raw=(folder/'route/routed.bit').read_bytes()
    check(digest(raw)==info['sha256'],'bitstream mismatch')
    stamp=b'\x00Date: '+info['date'].encode()+b'\x00'
    check(raw[:512].count(stamp)==1,'ambiguous bitgen timestamp')
    # Raw Radiant output is never edited. Only the nonconfiguration Date field
    # in the separate release copy can vary, and the entire result must match.
    exact=raw.replace(stamp,b'\x00Date: '+ref['date'].encode()+b'\x00',1)
    check(digest(exact)==golden(a)==ref['sha256'],'different from the hardware-tested file')
    path=folder/'release.bit'
    if path.exists():
        check(path.read_bytes()==exact,'existing release copy has changed')
    else:
        path.write_bytes(exact)
    (folder/'SHA256SUMS').write_text(golden(a)+'  release.bit\n'+info['sha256']+'  route/routed.bit\n')
    print(a, 'unchanged configuration, raw bitstream SHA-256',info['sha256'],flush=True)
    print(a, 'verified byte-identical release',path,golden(a),flush=True)

