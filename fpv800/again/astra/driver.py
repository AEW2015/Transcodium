"""Stage only the frozen LPC7 module sources in a private build tree."""
from pathlib import Path
from stage import HERE,digest,H2C,WORDS,C2H,edit
import sys
import json
import difflib

SOURCE=Path.home()/'Transcodium-Lattice-AV1-AV2/loadouts/lattice-av1-av2/bench/certuspro/pcie_av1/linux'
BASE={
 'lpc7.h':'a8d4396962b5ff8272ea63acafb76c2cd133a3925a51f2aa8ac38bf9f3faa185',
 'lpc7.c':'be356fbf69c3717aa75e18a835ab570d94de3ef4468793020f9332a65dc7f86a',
 'Makefile':'083d27f877b697e4df6287fb2edafc9e36fdf87e8029f3058b2532cf20deab1f',
 'lpc7.ko':'f7fd7920012fb88efa013e41e5430377320b21ee9a4a85e255a9963f17d3e259',
}
UPDATED='604c1f8a8f351f4601c0d05faf82f0644a7fd1e688e3b775ef6318fa85cda219'
def stage(folder):
    folder=Path(folder).resolve()
    if folder.parent!=HERE or not folder.name.startswith('driver.'):
        raise ValueError('Only a private build directory is supported')
    prepared={}
    for name,h in BASE.items():
        raw=(SOURCE/name).read_bytes()
        if digest(raw)!=h:
            raise ValueError(name+' original has changed')
        if name=='lpc7.ko':continue
        if name=='lpc7.h':
            text=edit(raw.decode(),'#define LPC7_BYTES (1920U * 1088U * 3U / 2U)',f'#define LPC7_BYTES {H2C}U')
            patch=''.join(difflib.unified_diff(raw.decode().splitlines(True),text.splitlines(True),
                        fromfile='a/lpc7.h',tofile='b/lpc7.h'))
            raw=text.encode()
            if digest(raw)!=UPDATED: raise ValueError('unexpected staged header')
            (folder/'lpc7.patch').write_text(patch)
        if name=='lpc7.c':
            text=edit(raw.decode(),'CertusPro-NX LPC7 fixed, fenced 1080p I420 roundtrip','CertusPro-NX LPC7 short 1150976-byte input, fenced 524288-byte output')
            patch+=''.join(difflib.unified_diff(raw.decode().splitlines(True),text.splitlines(True),
                        fromfile='a/lpc7.c',tofile='b/lpc7.c'))
            raw=text.encode()
            if digest(raw)!='4fcdf163c309e690a6027621badc2101f3991e1465a5c759cd9916e2f53f6ff0':
                raise ValueError('unexpected staged C source')
            (folder/'lpc7.patch').write_text(patch)
        prepared[name]=digest(raw)
        (folder/name).write_bytes(raw)
    (folder/'inputs.json').write_text(json.dumps(dict(original=BASE,staged=prepared,
        h2c_bytes=H2C, h2c_words=WORDS, c2h_bytes=C2H, c2h_words=C2H//4),indent=2)+'\n')
if __name__=='__main__':
    stage(sys.argv[1])
