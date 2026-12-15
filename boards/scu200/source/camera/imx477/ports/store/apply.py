"""Move the one-tile payload from UltraRAM to BRAM in a staged source tree."""
from pathlib import Path


def stage(source):
    wrapper = source.resolve() / "rtl/prores/prores_av1_fixed_axi.sv"
    original = Path(__file__).resolve().parents[4] / "rtl"
    if wrapper.is_symlink() or wrapper.resolve().is_relative_to(original):
        raise ValueError("Use a temporary copy of the RTL")
    text = wrapper.read_text()
    before = ".PACKED_ULTRARAM(1)"
    if text.count(before) != 1:
        raise ValueError("Unexpected wrapper or already staged")
    wrapper.write_text(text.replace(before, ".PACKED_ULTRARAM(0)"))
