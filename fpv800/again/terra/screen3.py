from screen import *
presets={
  'none':BASE,
  'small':(2,32,14,1,48,1,8,12),
  'edge':(2,34,14,1,48,1,12,10),
  'edge2':(3,38,14,1,48,1,16,10),
  'sharp':(2,28,14,1,48,1,15,12),
  'large':(3,36,14,1,48,1,22,10),
  'tiny':(2,32,12,2,48,2,6,8)}
if __name__=='__main__':
 for clip in ('01','02'):screen(clip,45,presets,'select')
