"""Check that only one register declaration changed and that the RTL results match H/ready."""
from pathlib import Path
from hashlib import sha256
import json, difflib
from stage import HERE, ROOT, DMA, BEFORE, AFTER, patch
assert __debug__
reference=HERE.parent/'ready'
def digest(p):
    return sha256(p.read_bytes()).hexdigest()
assert digest(reference/'verified.json')=='33957693f833da4194191d70ab66d4b8de80d136be32942a101d451ee2c7d501'
source=(ROOT/'again/cad/H/ready/rtl'/DMA).read_bytes()
candidate=patch(source)
for invalid in (candidate,source+b'\n',(ROOT/'again/cad/H/view/rtl'/DMA).read_bytes()):
    try:
        patch(invalid)
    except ValueError:
        continue
    raise RuntimeError('unexpected input accepted')
old=b'    reg [11:0] credit_grants, credit_spent, credit_nh_q;'
new=b'''    reg [11:0] credit_grants;
    (* syn_preserve=1, syn_keep=1 *) reg [11:0] credit_spent;
    reg [11:0] credit_nh_q;'''
assert source.count(old)==candidate.count(new)==1
assert candidate.replace(new,old)==source
delta=difflib.unified_diff(source.decode().splitlines(True),candidate.decode().splitlines(True),'a/'+DMA,'b/'+DMA)
assert ''.join(delta)==(HERE/'credit.patch').read_text()
inputs=(reference/'H_p6/inputs.sha256').read_text()
assert inputs.count(BEFORE)==1
assert inputs.replace(BEFORE,AFTER)==(HERE/'H_p6/inputs.sha256').read_text()
records=[]
for loc in (reference,HERE):
    obj=json.loads((loc/'verified.json').read_text())
    assert obj.pop('input_hashes')==digest(loc/'H_p6/inputs.sha256')
    assert obj.pop('executable')==(loc/'H_p6/binary.sha256').read_text().split()[0]
    records.append(obj)
assert records[0]==records[1]
print('PASS: credit_spent declaration only, source pins and 10 replay matches plus same abort edge')
