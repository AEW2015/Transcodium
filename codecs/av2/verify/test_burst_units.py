"""Run the AV2 rolling-budget and superblock queue regressions in Icarus."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
RTL = HERE.parent/'rtl'


def test_burst_units():
    with TemporaryDirectory(prefix='av2-burst-units-') as tmp:
        sim = Path(tmp)/'sim'
        for early in (0, 1):
            subprocess.run(['iverilog', '-g2012', '-s', 'av2_burst_tb',
                            f'-Pav2_burst_tb.EARLY={early}', '-o', sim,
                            RTL/'av2_budget.sv', RTL/'av2_superblock.sv',
                            HERE/'av2_burst_tb.sv'], check=True)
            subprocess.run(['vvp', sim], check=True)


if __name__ == '__main__':
    test_burst_units()
