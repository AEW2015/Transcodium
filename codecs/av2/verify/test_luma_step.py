"""Run the standalone exposure-step detector regression in Icarus."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def test_luma_step():
    with TemporaryDirectory(prefix='av2-luma-step-') as tmp:
        sim = Path(tmp)/'sim'
        subprocess.run(['iverilog', '-g2012', '-s', 'av2_luma_step_tb', '-o', sim,
                        HERE.parent/'rtl/av2_luma_step.sv', HERE/'av2_luma_step_tb.sv'],
                       check=True)
        subprocess.run(['vvp', sim], check=True)


if __name__ == '__main__':
    test_luma_step()
