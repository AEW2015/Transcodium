"""Compile the real translation unit to an object only. No module is installed."""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parents[1]


def compile_driver(headers):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "driver"
        shutil.copytree(HERE / "driver", out)
        (out/"m6_build.h").write_text('#define M6_IMAGE_BASE_ID "'+'1'*64+'"\n'
            '#define M6_SOF_SHA256 "'+'2'*64+'"\n#define M6_TOKEN_HEX "1111111111111111"\n'
            '#define M6_TOKEN_LO 0x11111111u\n#define M6_TOKEN_HI 0x11111111u\n')
        subprocess.run(["make","-C",str(headers.resolve()),"M="+str(out),"W=1","-j1","hawkeye.o"],check=True)


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("headers", type=Path)
    compile_driver(p.parse_args().headers)
