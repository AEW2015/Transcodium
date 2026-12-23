"""Directly plot key and inter events and the measured recovery in the D streams."""
from pathlib import Path
import sys,csv,statistics,json
root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root))
from C.bench.plot import Art,header,export,FG,BG,GRID,INNER,BOX,TEAL,PINK,BLUE,ORANGE,NOTE,D,radar

def keys():
    traces=list(csv.DictReader((root/'D/keys/recovery.csv').open()))
    scores=json.loads((D/'keyframes.json').read_text())
    proof=json.loads((root/'D/keys/summary.json').read_text())
    a=header(1800,950,'How quickly does the decoder recover?',
             'D   /   480p30 hardware packets   ·   Picture 9 removed in replay   ·   16 matched videos   ·   Each row spans one second')
    for k,(label,color) in enumerate([('Keyframe',TEAL),('Inter frame',BLUE),('Lost / held',PINK),('Decoded drift',ORANGE)]):
        x=58+k*321
        a.rect(x,206,23,23,color,5)
        a.txt(x+36,226,label,24,FG)
    a.mono(1743,225,'FRAME NUMBERS FROM 0',20,NOTE,'end')
    a.rect(42,262,1716,496,BOX,18)
    x0=335
    a.mono(70,315,'POLICY',20,NOTE)
    a.mono(1495,315,'VMAF¹',19,NOTE,'end')
    a.mono(1728,315,'RECOVERY²',19,NOTE,'end')
    for i in range(30):
        a.mono(x0+i*34+14,315,str(i),18,PINK if i==9 else FG,'middle')
    for j,row in enumerate(scores):
        y=363+j*85
        a.line(70,y-23,1728,y-23,GRID)
        a.txt(70,y+23,row['label'],26,FG,fit=248)
        g=row['group'];summary=proof['groups'][g]
        sample=[t for t in traces if t['group']==g and t['scene']!='cam']
        assert len(sample)==480
        for i in range(30):
            ticks=[t for t in sample if int(t['frame'])==i]
            assert len(ticks)==16 and len({t['key'] for t in ticks})==1
            wrong=sum(int(t['full_match'])==0 for t in ticks)
            c=PINK if i==9 else TEAL if int(ticks[0]['key']) else ORANGE if wrong else BLUE
            x=x0+i*34
            a.rect(x,y-5,28,38,c,5)
            if c in (TEAL,PINK):a.mono(x+14,y+22,'K' if c==TEAL else '×',20,BG,'middle')
        a.mono(1495,y+23,f"{row['held_vmaf']:.2f}",26,FG,'end')
        ms=summary['median_recovery_ms']
        value=f"{ms:.1f} ms" if ms!=None else '≥700 ms'
        a.mono(1728,y+23,value,26,TEAL if ms!=None else ORANGE,'end')
    a.txt(55,811,'¹ Intact mean on a common 1080p reference. Gold marks any deviation from that stream’s intact coded pixels in at least one clip.',22,NOTE,bold=False,fit=1690)
    a.txt(55,853,'² Median to a permanent match among recovered clips. A 30-frame interval has no further key in this window. See the longer replay for its next key.',22,NOTE,bold=False,fit=1690)
    a.txt(55,895,'The receiver holds frame 8 for the missing tick. The key at frame 11 was requested in advance. No radio or feedback delay was measured.',22,NOTE,bold=False,fit=1690)
    export(a,'keyframes',1800,950,'Keyframe spacing, single-picture loss and exact recovery')
if __name__=='__main__':
    keys()
    radar('transport')
