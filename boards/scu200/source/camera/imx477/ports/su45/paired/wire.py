"""Wire the locally generated PCIe example directly to stream_platform."""
from pathlib import Path
import re
import shutil
import subprocess
import sys

SOURCE = Path(__file__).resolve().parents[5]


def declarations(platform):
    # wire_full_shell.py consumes one declaration per line in wrapper order.
    # Keep the pattern selector separate from the G30 camera interface to
    # reproduce the port order of the validated cam6 wrapper.
    header = platform.read_text().split("module stream_platform (\n", 1)[1].split("\n);", 1)[0]
    ports = {}
    for line in header.splitlines():
        direction, kind, tail = line.strip().rstrip(",").split(maxsplit=2)
        if direction not in ("input", "output") or kind != "wire":
            raise ValueError(f"Unexpected port declaration {line}")
        width = ""
        if tail.startswith("["):
            width, tail = tail.split(maxsplit=1)
        for name in tail.split(", "):
            ports[name] = f"{direction} {width} {name};\n"
    del ports["cam_link_pattern"]
    return "".join(ports[name] for name in sorted(ports))


def wire(pcie, out):
    platform = out / "platform"
    interface = pcie / "stream-ports.vh"
    interface.write_text(declarations(platform / "stream_platform.sv"))
    subprocess.run([sys.executable, "-B", SOURCE / "vivado/wire_full_shell.py",
                    interface, pcie / "pcie_app_lite.v",
                    pcie / "example/scu200_pcie_ex/imports/xilinx_pcie4_uscale_ep.v",
                    platform], check=True)
    app = platform / "pcie_app_codec_board.v"
    text = app.read_text()
    for old, new in (
        ("microblaze_v_preset_wrapper codec_platform (",
         "wire cam_link_pattern;\n  stream_platform codec_platform (\n    .cam_link_pattern(cam_link_pattern),"),
        ("imx477_live (", "imx477_live (\n    .pattern(cam_link_pattern),"),
    ):
        if text.count(old) != 1:
            raise ValueError(f"Expected one {old} in generated shell")
        text = text.replace(old, new)
    app.write_text(text)
    for path in (app, platform / "pcie_codec_board_top.v"):
        if "lpddr" in path.read_text().lower():
            raise ValueError(f"Unexpected external memory ports in {path}")
    shutil.copyfile(pcie / "example-common.xdc", platform / "example-common.xdc")


if __name__ == "__main__":
    wire(*map(Path, sys.argv[1:]))
