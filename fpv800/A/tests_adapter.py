"""Offline LPC7 envelope rejection tests using previously captured requester outputs."""
from pathlib import Path
import struct
import unittest
import lpc7a as a


class Frames(unittest.TestCase):
    def test_native(self):
        d=Path(__file__).parent/'build/dma'
        for i,(w,h) in enumerate(a.SHAPES,1):
            with self.subTest(w=w,h=h):
                src=memoryview((d/f'{i}.i420').read_bytes())
                self.assertEqual(a.pack(src,w,h),(d/f'{i}.tiled').read_bytes())
                fid=a.frame_id(0x1234567890+i,w,h)
                env=(d/f'{i}.env').read_bytes()
                self.assertEqual(a.parse(env,fid),(d/f'{i}.obu').read_bytes())
                n=struct.unpack_from('<I',env,len(env)-12)[0]
                for offset in (0,1,n-64,n-56,n-48,n-44,n-36,n-24,n-16,n-8,n-4,n+12,len(env)-16,len(env)-9,len(env)-5):
                    with self.subTest(corruption_at=offset):
                        altered=bytearray(env)
                        altered[offset]^=1
                        with self.assertRaises(ValueError):
                            a.parse(bytes(altered),fid)

    def test_ids(self):
        for k,fps in enumerate(a.FPS):
            for j,(w,h) in enumerate(a.SHAPES):
                fid=a.frame_id(3,w,h,fps)
                self.assertEqual(fid,((k*8+j)<<56)+3)
                self.assertEqual(a.geometry(fid),(w,h))
        for value in (-1,1<<56):
            with self.assertRaises(ValueError): a.frame_id(value,640,360)
        for value in (-1,5<<56,1<<61):
            with self.assertRaises(ValueError): a.geometry(value)


if __name__=='__main__':
    unittest.main()
