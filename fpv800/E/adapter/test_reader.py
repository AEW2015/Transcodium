"""Purely offline, isolated child-process tests on ordinary files."""
import json
import os
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import reader


def fixture_command(path,probe):
    code="""import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import reader
if sys.argv[3]=='probe':
    def forbidden(*args):raise AssertionError('register read attempted during probe')
    reader.t._mapped_sample=forbidden
try:reader._serve(sys.argv[3]=='probe',Path(sys.argv[2]))
except ValueError:sys.exit(3)
"""
    return [sys.executable,'-I','-B','-u','-c',code,str(reader.SOURCE.parent),str(path),'probe' if probe else 'read']


def frame(fid,gen):
    h=(fid>>56)&7
    key=fid>>61
    n=(8160,15232,18360,32640,69360)[h]
    words=[0]*1024
    words[0]=0x3743504c
    words[9]=16
    words[1]=2
    words[12]=fid&0xffffffff
    words[13]=fid>>32
    words[32:40]=[gen,0 if key else n,n,n,(n+63)//64,50,123,321]
    buf=bytearray(524288)
    end=61440*8+40
    struct.pack_into('<IIQ',buf,len(buf)-16,0x37525043,end,0)
    struct.pack_into('<QHBBI',buf,end-16,fid,8,key,160,0x43383030)
    return SimpleNamespace(frame_id=fid,envelope=bytes(buf),c2h_words=131072),struct.pack('<1024I',*words)


class Reader(unittest.TestCase):
    def setUp(self):
        d=TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.fixture=Path(d.name)/'bar'
        self.fixture.write_bytes(bytes(4096))

    def test_isolated_probe_no_read(self):
        with reader._open(fixture_command(self.fixture,True),True):pass

    def test_untrusted_frame(self):
        sub,words=frame(42,111)
        for index in [len(sub.envelope)-16,61440*8+24,61440*8+34,61440*8+35]:
            bad=bytearray(sub.envelope)
            bad[index]^=1
            with self.assertRaises(ValueError):
                reader._completion(SimpleNamespace(frame_id=42,c2h_words=131072,envelope=bad),110)

    def test_stale_generation(self):
        sub,words=frame(42,111)
        self.fixture.write_bytes(words)
        with self.assertRaises(RuntimeError):
            with reader._open(fixture_command(self.fixture,False),False) as client:
                client.request(42,111)

    def test_lifetime_and_profiles(self):
        gen=0xfffffffe
        calls=[]
        def command(probe):
            calls.append(probe)
            return fixture_command(self.fixture,probe)
        with patch.object(reader,'_command',command), patch.object(reader,'_check_driver'), \
             patch.object(reader.t,'NODE',self.fixture),self.fixture.open('rb') as fp:
            with reader.session():
                with self.assertRaises(RuntimeError):
                    with reader.session():pass
                for profile in (0,1,2,3,4,8,9,16,17,24,25):
                    for key in (False,True):
                        fid=(int(key)<<61)|(profile<<56)|123
                        sub,words=frame(fid,(gen+1)&0xffffffff)
                        self.fixture.write_bytes(words)
                        fd=fp.fileno()
                        with self.assertRaisesRegex(ValueError,'wrong driver fd'):
                            reader.snapshot(fd,sub,gen)
                        # Replace only the real driver's device-type test.
                        with patch.object(reader.stat,'S_ISCHR',return_value=True):
                            row=reader.snapshot(fd,sub,gen)
                        self.assertEqual(row['generation'],(gen+1)&0xffffffff)
                        self.assertEqual(row['max_first_latency'],50)
                        self.assertEqual(row['read_wait'],123)
                        gen=row['generation']
            with self.assertRaisesRegex(ValueError,'no reader session'):
                reader.snapshot(fd,sub,gen)
        self.assertEqual(calls,[False])

    def test_command_surface(self):
        args=reader._command(False)
        self.assertEqual(args[args.index('--cap-drop')+1],'ALL')
        self.assertEqual(args[args.index('--network')+1],'none')
        self.assertEqual(args[args.index('--security-opt')+1],'no-new-privileges')
        self.assertIn('--read-only',args)
        self.assertEqual(sum(s.endswith(',readonly') for s in args),2)
        self.assertNotIn('--privileged',args)
        self.assertNotIn('--device',args)
        self.assertNotIn('--cap-add',args)
        self.assertTrue(all('/sys' not in s and '/dev' not in s for s in args))


if __name__=='__main__':unittest.main()
