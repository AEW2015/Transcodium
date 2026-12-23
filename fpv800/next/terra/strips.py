"""Independent decoder record packer for 2×8 chroma strips in a 272-byte record."""
from hashlib import sha256
import numpy as np
from review.last import Repack
class Strips(Repack):
    width=2
    def digest(self):
        self.y_out[:]=self.y
        # [plane,SB_y,y1,y0,ry,SB_x,x1,x0,rx]
        levels=self.uv[:,:,:,:,0,:,:,:,::self.width]
        expected=np.repeat(levels,self.width,axis=-1)
        if not np.all(self.uv==expected[:,:,:,:,None,:,:,:,:]):
            raise ValueError('nonconstant chroma strip')
        packed=levels.transpose(1,4,2,5,3,6,7,0).reshape(-1,16//self.width)
        self.records[:,256:256+16//self.width]=packed
        return sha256(self.records).hexdigest()

class Columns(Strips):
    width=1
