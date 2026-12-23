"""Positive and negative controls against the original grouped and split reset rows."""
import json
from pathlib import Path
import tempfile

import audit as a
route=a.HERE.parent/"A/build/route"
db=json.loads((a.HERE/"control.json").read_text())
text=(route/"routed.twr").read_text()
uc=a.sections(text)[1]
assert uc==a.split_reset_report(db["unconstrained"]) and uc!=db["unconstrained"]
lines=[a.normalized(x) for x in (route/"uncoveredConn.log").read_text().splitlines() if x.strip()]
assert len(lines)==10 and len(db["uncovered_connections"])==9
assert a.physical_terms(lines)==a.physical_terms(db["uncovered_connections"])
assert len(a.physical_terms(lines))==10
log=(route/"timing.log").read_text()
with tempfile.TemporaryDirectory(dir=a.HERE) as tmp:
    d=Path(tmp)
    (d/"cdcRegisters.log").write_text((route/"cdcRegisters.log").read_text())
    def check(rows,valid=False):
        issues=[]
        (d/"uncoveredConn.log").write_text("\n".join(rows))
        a.dump_info(d,log,99.9904,db,issues)
        assert (not issues)==valid, issues
    check(lines,True)
    check(lines[:-1])
    check(lines+[lines[0]])
    check(db["uncovered_connections"])  # grouped reset has one fewer row than timing.log
    for old,new in [
        ("reset250_reg[1]","reset250_reg[0]"),
        ("reset250_reg[1]","reset250_reg[2]"),
        ("reset_n_i","reset_n_alt"),
        ("transaction_up","other_up"),
        ("RNINTOBA/C","RNINTOBA/B"),
        ("endpoint.physical_up","physical_up"),
        ("link_led_n_c","another_led"),
    ]:
        mutation=[x.replace(old,new) for x in lines]
        assert mutation!=lines
        check(mutation)
for old,new in [("reset250_reg[1]","reset250_reg[0]"),("Listing 3 End Points","Listing 2 End Points"),
                ("No arrival time","No required time"),("perst_n","perst_X")]:
    mutation=uc.replace(old,new)
    assert mutation not in (db["unconstrained"],a.split_reset_report(db["unconstrained"]))
print("PASS grouped and split reset equivalence and 14 rejection cases")
