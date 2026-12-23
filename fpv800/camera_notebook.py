"""Exercise the local Jupyter camera display path without changing FPGA state."""
from pathlib import Path
import nbformat as nb
from nbclient import NotebookClient
import json
src="""from pathlib import Path
import sys, fcntl, os
demo=Path.home()/'Transcodium-Lattice-AV1-AV2/loadouts/lattice-av1-av2/bench/certuspro/demo'
sys.path.insert(0,str(demo))
sys.path.insert(0,str(Path.home()/"Transcodium-CertusPro-AV1/fpv800"))
from i420_preview import watch_i420
from direct_camera import camera
import i420_preview
i420_preview.open_cn2=camera
def preview(frames=None):
    with (Path.home()/'.cache/lattice-camera/camera.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return watch_i420('/dev/video0',frames=frames)
"""
if __name__=='__main__':
    nbk=nb.v4.new_notebook(cells=[
    nb.v4.new_markdown_cell('# CrossLinkU input monitor\nThe local preview uses a latest-frame queue. Its rate is the Jupyter submission rate. The encoder study uses independent timed runs. This monitor never reprograms either board.'),
    nb.v4.new_code_cell(src),
    nb.v4.new_code_cell('import json\nrun=preview(960)\nprint(json.dumps(run,indent=2))'),
    nb.v4.new_code_cell('repeat=preview(30)\nprint(json.dumps(repeat,indent=2))'),
    nb.v4.new_markdown_cell('Run `preview()` for a continuous session. Interrupt the kernel to release the camera.')])
    nbk.metadata.kernelspec=dict(name='scu200-camera',display_name='Python (SCU200 Camera)',language='python')
    NotebookClient(nbk,kernel_name='scu200-camera',timeout=180).execute()
    for cell in nbk.cells[2:4]:
        assert any('image/jpeg' in o.get('data',{}) for o in cell.outputs)
        print(next(o.text for o in cell.outputs if 'text' in o))
    nb.write(nbk,'reports/input-monitor.ipynb')
