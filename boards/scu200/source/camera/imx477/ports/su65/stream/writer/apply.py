"""Replace one staged SU65P tile RAM with a backpressured byte stream."""
from pathlib import Path
from shutil import copyfile


def stage(common: Path):
    old_ports = """    input logic [BYTE_ADDRESS_WIDTH-1:0] read_address,
    output logic [7:0] read_data,
    output logic [BYTE_ADDRESS_WIDTH:0] size"""
    new_ports = """    output logic byte_valid, byte_last,
    output logic [7:0] byte_data,
    input logic byte_ready"""
    old_wire = ".read_address, .read_data, .size"
    new_wire = ".byte_valid, .byte_last, .byte_data, .byte_ready"
    for name in ("adaptive", "residual", "fixed"):
        path = common / f"av1_{name}_tile.sv"
        text = path.read_text()
        if text.count(old_ports) != 1 or text.count(old_wire) != 1:
            raise ValueError(f"Unexpected staged tile writer interface in {path}")
        path.write_text(text.replace(old_ports, new_ports).replace(old_wire, new_wire))
    copyfile(Path(__file__).with_name("tile_bytes.sv"), common / "tile_bytes.sv")
