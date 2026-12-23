from screen import *
presets={
  'none':BASE,
  'coupled':(4,48,12,2,48,3,6,12),
  'coupled2':(3,40,12,2,48,2,8,8),
  'coupled3':(3,32,12,2,48,2,10,12),
  'coupled4':(4,48,14,2,48,5,6,8),
  'coupled5':(3,44,14,2,48,1,14,10),
  'clean':(0,0,0,0,48,3,4,8),
  'small':(2,32,14,1,48,1,8,12)}
if __name__=='__main__':
 for clip in ('01','02'):screen(clip,20,presets,'tune')
