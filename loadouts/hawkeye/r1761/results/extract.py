from pathlib import Path
import sys,hashlib,subprocess,struct,csv
for name,pattern in [('camera','vid-prores-lt-blackmagic.mov'),('bunny','big*bt709.mov')]:
 p,=(Path.home()/'Downloads').glob(pattern)
 d=Path(name);d.mkdir()
 proc=subprocess.Popen([sys.argv[1],'-v','error','-i',p,'-map','0:v:0','-c:v','copy','-f','data','-'],stdout=subprocess.PIPE)
 sizes=[]
 with open(name+'.csv','x') as f:
  w=csv.writer(f);w.writerow(('index','size','sha256'))
  while h:=proc.stdout.read(8):
   n,magic=struct.unpack('>I4s',h);assert magic==b'icpf' and 8<n<10000000
   b=h+proc.stdout.read(n-8);assert len(b)==n and struct.unpack_from('>HH',b,16)==(3840,2160)
   i=len(sizes); (d/f'{i}.prores').write_bytes(b);sizes.append(n);w.writerow((i,n,hashlib.sha256(b).hexdigest()))
 assert proc.wait()==0
 print(name,len(sizes),sum(sizes),min(sizes),max(sizes),sum(x>2097152 for x in sizes),hashlib.sha256(p.read_bytes()).hexdigest(),flush=True)
