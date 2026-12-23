"""Decode an actual transition and pool the two D camera recordings by distance from each key."""
from pathlib import Path
import sys,statistics
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from C.bench.videos import *
from totals import savecsv

paths=[E/f'boardD-live{i}/D-480p30/cam' for i in (1,3)]
data=[jread(d/'scores.json') for d in paths]
for d,s in zip(paths,data):
    m=jread(d/'encode.json')
    assert m['keys']==list(range(0,960,30)) and len(s['bytes'])==960 and sha(d/'stream.obu')==m['obu_sha256']
    assert s['selected']==s['d50_source']==list(range(960))
profile=[]
for j in range(30):
    row={'offset':j,'coded':64,'key':int(j==0)}
    for key in ['held_vmaf','held_ssim','bytes','service_ms','delay_ms']:
        series=[x for s in data for x in s[key][j::30]]
        assert len(series)==64
        row[key]=statistics.mean(series)
        row[key+'_p95']=float(np.percentile(series,95))
    profile.append(row)
savecsv(D/'key-detail.csv',profile)
(D/'key-detail.json').write_text(json.dumps(profile,indent=1))
cmd=[*BASE,'-c:v','libdav1d','-f','obu','-i',paths[0]/'stream.obu','-vf',
     "select=between(n\\,479\\,484),crop=854:480:0:0,scale=1920:1080:flags=bicubic,setsar=1",
     '-frames:v','6','-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
frames=np.frombuffer(subprocess.check_output(cmd),np.uint8).reshape(6,SIZE)
panel=np.full((1046,1920,3),BG,np.uint8)
txt(panel,'On-chip D   /   480p30   /   Live chart through a periodic keyframe',22,46,1.15,TEAL)
txt(panel,'AV1   /   Camera run 1   /   No loss',1375,45,.85,WHITE)
for j,pic in enumerate(frames):
    k=479+j; idx=k%30
    x=640*(j%3);y=70+464*(j//3)
    title='Previous inter' if j==0 else 'KEY' if j==1 else f'Inter +{idx}'
    txt(panel,title,x+17,y+35,.92,GOLD if idx==0 else WHITE)
    txt(panel,f"Frame {k}    {data[0]['bytes'][k]} B",x+322,y+35,.78,NOTE)
    panel[y+50:y+406,x+3:x+636]=img(pic,(633,356))
    txt(panel,f"VMAF {data[0]['held_vmaf'][k]:5.2f}     SSIM {data[0]['held_ssim'][k]:.3f}     +{(j-1)/30*1e3:.0f} ms".replace('+-','-'),x+17,y+444,.81,TEAL)
txt(panel,'Individual scores use the 1080p reference. The time axis counts source ticks relative to frame 480. Shown at reduced size.',20,1026,.84,NOTE)
jpg('key-detail',panel)
print('PASS',[(p['offset'],round(p['held_ssim'],3),round(p['held_vmaf'],2),round(p['bytes'])) for p in profile[:6]])
