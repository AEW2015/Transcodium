import sys,subprocess,hashlib,json
from pathlib import Path
HERE=Path(__file__).resolve().parent
BUILD=HERE/'build'
sys.path.insert(0,str(HERE.parent))
SIM=BUILD/'obj/Vprobe'
def fixed_source():
    assert (HERE/'map_match.json').is_file()
    subprocess.run(['sha256sum','--check','--quiet',BUILD/'binary.sha256'],check=True,cwd=HERE)
