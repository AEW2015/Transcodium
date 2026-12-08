#!/usr/bin/env python3
"""Replay the original Sony packet order through the surface reorder RTL."""

import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
SONY_SHA256 = "9343f4e3b636fe0f972086d8b4d804793d05a231d959b0ad085b1fa8b8c1a298"
TICK_MASK = (1 << 64) - 1


def vectors(manifest):
    inventory = json.loads(manifest.read_text())
    packets = inventory["packets"]
    if (inventory["source_sha256"] != SONY_SHA256 or inventory["time_base"] != [1, 30000] or
            len(packets) != 435 or sorted(row["display_index"] for row in packets) != list(range(435))):
        raise ValueError("expected the complete original Sony packet inventory")
    incoming, outgoing = [], []
    for decode_index, packet in enumerate(packets):
        display_index = packet["display_index"]
        pts, dts = packet["pts"], packet["dts"]
        if pts != display_index * 1001 or dts != (decode_index - 1) * 1001 or packet["duration"] != 1001:
            raise ValueError(f"original timing differs at decode picture {decode_index}")
        payload = ((decode_index % 16) << 160) | (decode_index << 128) | ((pts & TICK_MASK) << 64) | (dts & TICK_MASK)
        incoming.append(f"{display_index:08x}{payload:041x}\n")
        outgoing.append((display_index, f"{payload:041x}\n"))
    return "".join(incoming), "".join(payload for _, payload in sorted(outgoing))


def simulator_options(parser):
    parser.add_argument("--iverilog", default="iverilog")
    parser.add_argument("--iverilog-base", type=Path)
    parser.add_argument("--vvp", default="vvp")


def simulate(module, root, args, *plusargs, parameters=(), sources=()):
    top = f"{module}_tb"
    binary = root / "test.vvp"
    base = ["-B", args.iverilog_base] if args.iverilog_base else []
    overrides = [f"-P{top}.{assignment}" for assignment in parameters]
    subprocess.run([args.iverilog, *base, "-g2012", "-s", top, *overrides, "-o", binary,
                    *((HERE / source) for source in sources), HERE / f"{module}.sv", HERE / f"{top}.sv"], check=True)
    subprocess.run([args.vvp, binary, *plusargs], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sony_packet_manifest", type=Path)
    simulator_options(parser)
    args = parser.parse_args()
    incoming, outgoing = vectors(args.sony_packet_manifest)
    with TemporaryDirectory(prefix="hawkeye-avc-display-") as temporary:
        root = Path(temporary)
        inputs, expected = root / "input.hex", root / "expected.hex"
        inputs.write_text(incoming)
        expected.write_text(outgoing)
        simulate("avc_uhd_display_order", root, args, f"+INPUTS={inputs}", f"+EXPECTED={expected}")


if __name__ == "__main__":
    main()
