"""Ordinary file fixture. No device or driver access."""
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from telemetry import _mapped_sample, _sample
with TemporaryDirectory() as d:
    fake=Path(d)/'fake'
    for profile in range(5):
        for key in [0,1]:
            n=(8160,15232,18360,32640,69360)[profile]
            fid=(key<<61)|(profile<<56)|888
            words=[0]*1024
            words[0]=0x3743504c;words[9]=16;words[1]=2;words[12]=888;words[13]=fid>>32
            words[32:40]=[3,0 if key else n,n,n,(n+63)//64,40,123,234]
            fake.write_bytes(pack('<1024I',*words))
            data=_mapped_sample(fake,fid,2)
            assert data['generation']==3 and data['read_wait']==123
            for index in [0,1,9,12,13,14,32,33,34,35,36]:
                bad=words.copy();bad[index]^=1
                try: _sample(bad.__getitem__,fid,2)
                except ValueError: pass
                else: raise ValueError('undetected register corruption')
print('PASS ten file snapshots and 110 mutated controls')
