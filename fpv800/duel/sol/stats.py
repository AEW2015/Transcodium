from trial import data,np,size,w,h
import cv2
cv2.setNumThreads(1)
for j in range(1,17):
 path,ref=data(f'{j:02}')
 with path.open('rb') as f:
  rows=[]
  prev=None
  for i in range(90):
   raw=f.read(size)
   if i%3:continue
   y=np.frombuffer(raw,np.uint8)[:w*h].reshape(h,w)
   a=y[::4,::4]
   b=cv2.blur(y,(9,9))[::4,::4]
   c=cv2.blur(y,(3,3))[::4,::4]
   uv=np.frombuffer(raw,np.uint8)[w*h::16]
   if prev is not None:
    rows.append([a.std(),uv.std(),cv2.absdiff(a,prev).mean(),cv2.absdiff(b,a).mean(),cv2.absdiff(c,a).mean()])
   prev=a
 print(j,*np.around(np.mean(rows,axis=0),2))
