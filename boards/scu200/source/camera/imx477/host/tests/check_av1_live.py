"""Exercise the streaming notebook on an idle J31 cam6 device.

Run with the SCU200 Camera interpreter. This opens and stops the camera
three times and verifies client joins without saving any camera pictures.
"""
from pathlib import Path
from time import monotonic, sleep
import asyncio
import json
import os
import shutil
import socket
import http.client
import struct
import subprocess as sp
import sys
import nbformat
from nbclient import NotebookClient

ROOT=Path(__file__).resolve().parents[2]
WD=ROOT/'build/low-latency'
WD.mkdir(parents=True,exist_ok=True)
local_ffmpeg=Path(sys.executable).with_name('ffmpeg')
FF=os.getenv('SCU200_CAMERA_FFMPEG') or (local_ffmpeg if local_ffmpeg.is_file() else shutil.which('ffmpeg'))
port=8766
target=('127.0.0.1',port)

def busy():
    with socket.socket() as s:
        return s.connect_ex(target)==0

def sample():
    deadline=monotonic()+6
    while not busy():
        if monotonic()>deadline:
            raise RuntimeError('Listener did not open')
        sleep(.05)
    sleep(1.25)
    conn=http.client.HTTPConnection(*target,timeout=4)
    before=monotonic()
    try:
        conn.request('GET','/live.ivf')
        with conn.getresponse() as res:
            assert res.status==200
            header=res.read(32)
            assert header[:4]==b'DKIF'
            blocks=[]
            for i in range(75):
                meta=res.read(12)
                length,pts=struct.unpack('<IQ',meta)
                data=res.read(length)
                if not i:
                    first=(monotonic()-before)*1000
                    assert data.startswith(bytes.fromhex('12000a0b'))
                assert length==len(data) and pts==i
                blocks.append(meta+data)
    finally:
        conn.close()
    elapsed=monotonic()-before
    output=sp.run([FF,'-loglevel','error','-xerror','-f','ivf','-c:v','libdav1d','-threads','1','-i','pipe:0','-an','-fps_mode','passthrough','-f','null','-','-progress','pipe:1'],input=header+b''.join(blocks),stdout=sp.PIPE,check=True,timeout=6)
    assert b'frame=75\n' in output.stdout,output.stdout[-300:]
    # A second join on the other route must also start with a sequence header.
    conn=http.client.HTTPConnection(*target,timeout=4)
    try:
        conn.request('GET','/live.obu')
        with conn.getresponse() as response:
            assert response.status==200 and response.read(4)==bytes.fromhex('12000a0b')
    finally:
        conn.close()
    # Connect a real decoder directly to the running HTTP stream.
    player=sp.run([FF,'-hide_banner','-loglevel','error','-xerror','-probesize','32',
        '-analyzeduration','1','-flags','low_delay','-c:v','libdav1d','-max_frame_delay','1','-threads','1',
        '-f','ivf','-i',f'http://127.0.0.1:{port}/live.ivf','-frames:v','60','-fps_mode','passthrough',
        '-f','null','-','-progress','pipe:1'],check=True,timeout=8,stdout=sp.PIPE)
    assert b'frame=60\n' in player.stdout,player.stdout
    return dict(verified_ivf_frames=len(blocks),direct_player_frames=60,ivf_seconds=elapsed,
                cached_key_ms=first,obu_sequence_header=True)

async def main():
    doc=nbformat.read(ROOT/'camera-av1-low-latency.ipynb',as_version=4)
    nbformat.validate(doc)
    assert not busy()
    client=NotebookClient(doc,kernel_name=os.getenv('SCU200_CAMERA_KERNEL','scu200-camera'),timeout=40,resources={'metadata':{'path':str(ROOT)}})
    async with client.async_setup_kernel():
        async def send_interrupt():
            try:
                return await asyncio.to_thread(sample)
            finally:
                await client.km.interrupt_kernel()
        task=asyncio.create_task(send_interrupt())
        try:
            await client.async_execute_cell(doc.cells[1],1)
        except BaseException:
            print([o.get('traceback') for o in doc.cells[1].outputs if o.output_type=='error'])
            raise
        report=await task
        assert not busy()
        assert any('image/jpeg' in x.get('data',{}) for x in doc.cells[1].outputs)
        for o in doc.cells[1].outputs:
            if o.output_type=='stream': print(o.text.strip())
        def append(source):
            doc.cells.append(nbformat.v4.new_code_cell(source))
            return len(doc.cells)-1
        i=append("import json; print(json.dumps(stats))")
        await client.async_execute_cell(doc.cells[i],i)
        report['notebook']=json.loads(doc.cells[i].outputs[-1].text)
        # Rerun without a listener to verify that the device has been released.
        i=append("second = av1_live.watch(seconds=2, port=None, width=640); print('RESULT', json.dumps(second))")
        await client.async_execute_cell(doc.cells[i],i)
        report['restart']=json.loads(''.join(x.get('text','') for x in doc.cells[i].outputs).split('RESULT ')[-1].strip())
        i=append("raw = av1_live.watch(seconds=2, show=False); print('RESULT', json.dumps(raw))")
        await client.async_execute_cell(doc.cells[i],i)
        report['stream_only']=json.loads(''.join(x.get('text','') for x in doc.cells[i].outputs).split('RESULT ')[-1].strip())
        assert not busy() and not report['stream_only']['missing_ids']
        assert report['stream_only']['frames']>=55 and report['stream_only']['previews']==0
        print(json.dumps(report,indent=2))
        (WD/'bench.json').write_text(json.dumps(report,indent=2)+'\n')
        for key in ('notebook','restart'):
            assert report[key]['missing_ids']==0 and report[key]['previews']>40

if __name__ == '__main__':
    asyncio.run(main())
