#!/usr/bin/env python3
"""HawkEye V11d SRAM release tool. By default only check the local SVF."""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

SOF_SHA256 = "7973e35c2442e440d48116731ebaca2688509dbb459a7d8c9c2b8d3e1a0517cb"
SVF_SHA256 = "8fe9adf5ff310b9eb94773254f2051dd83a03e34de6bf79f4b4ce24e6b3e42c0"
SVF_NAME = "HawkEye-V11d.svf"
LOADER = ("openFPGALoader", "-c", "usb-blaster", "--misc-device", "02e240dd,10,HawkEye")
ID_CHECK = b"STATE RESET;\nSDR 32 TDI (FFFFFFFF) TDO (02E240DD) MASK (FFFFFFFF);\n"
TAP_RESET = b"STATE RESET;\nRUNTEST RESET 6 TCK;\n"


def checked(data, expected):
    if sha256(data).hexdigest() != expected:
        raise ValueError("Unexpected V11d file digest. Stop and verify the release files.")
    return data


def guard(raw):
    # Only the timestamp and source filename vary across identical conversions.
    raw = raw.replace(b"\r\n", b"\n")
    raw = re.sub(rb"(?m)^!Device #1: 10AX048E4 - [^\n]+$", b"!Device #1: 10AX048E4", raw)
    result = raw.replace(b"STATE IDLE;\n", ID_CHECK + b"STATE IDLE;\n", 1) + TAP_RESET
    # Pin the entire stream, including the Altera notice, delays, status mask and payload.
    return checked(result, SVF_SHA256)


def convert(sof, target):
    data = checked(sof.read_bytes(), SOF_SHA256)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "HawkEye-V11d.sof").write_bytes(data)
        subprocess.run(["quartus_cpf", "-c", "-q", "24.0MHz", "-g", "1.8", "-n", "p",
                        "HawkEye-V11d.sof", "raw.svf"], cwd=work, check=True)
        result = guard((work / "raw.svf").read_bytes())
    with target.open("xb") as out:
        out.write(result)


def cable():
    found = []
    for vendor in Path("/sys/bus/usb/devices").glob("*/idVendor"):
        port = vendor.parent
        if vendor.read_text().strip() == "09fb" and (port / "idProduct").read_text().strip() == "6001":
            found.append((port.name, (port / "devnum").read_text().strip()))
    if len(found) != 1:
        raise ValueError("Connect exactly one USB-Blaster I (09fb:6001) to the workstation.")
    return found[0]


def invoke(*args):
    cmd = [*LOADER, *args]
    print(" ".join(cmd), flush=True)
    completed = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, errors="replace", stdin=subprocess.DEVNULL)
    output = completed.stdout
    print(output, end="", flush=True)
    completed.check_returncode()
    if re.search(r"\berror\b|timeout|failed|problem -?\d+ written|isn't the one expected", output, re.I):
        raise ValueError("Loader reported a transfer or comparison error.")
    return output


def check_tap(report):
    indices = re.findall(r"(?im)^\s*index\s+(\d+):\s*$", report)
    ids = re.findall(r"(?im)^\s*idcode\s+(0x[0-9a-f]+)\s*$", report)
    lengths = re.findall(r"(?im)^\s*irlength\s+(\d+)\s*$", report)
    if indices != ["0"] or [int(value, 16) for value in ids] != [0x02E240DD] or lengths != ["10"]:
        raise ValueError("Expected one 0x02E240DD TAP with a 10-bit instruction register.")


def program(data):
    # File verification precedes any cable access. Use the checked bytes even if
    # the caller's original download is moved or replaced during discovery.
    checked(data, SVF_SHA256)
    with TemporaryDirectory() as tmp:
        copy = Path(tmp) / SVF_NAME
        copy.write_bytes(data)
        selected = cable()
        check_tap(invoke("--detect"))
        if cable() != selected:
            raise ValueError("The USB-Blaster changed during discovery.")
        print("Replacing SRAM once. Leave the cable and board powered.", flush=True)
        output = invoke("--index-chain", "0", str(copy))
        if "end of SVF file" not in output.splitlines():
            raise ValueError("The loader did not report SVF completion.")
    print("SVF playback completed. Verify PCIe identity, clock startup and both DDR banks before use.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--convert", type=Path, metavar="SOF",
                       help="offline conversion with Quartus Prime Pro 26.3. Requires a new output file")
    group.add_argument("--program-sram", action="store_true",
                       help="operator confirms handoff, exclusive reservation and all OPERATOR.md gates, then replaces SRAM once")
    parser.add_argument("svf", type=Path, nargs="?", default=Path(SVF_NAME),
                        help="SVF input or conversion output (default HawkEye-V11d.svf)")
    args = parser.parse_args()
    try:
        if args.convert:
            convert(args.convert, args.svf)
        data = checked(args.svf.read_bytes(), SVF_SHA256)
        print(f"Verified {args.svf}  SHA-256 {SVF_SHA256}", flush=True)
        if args.program_sram:
            program(data)
    except (OSError, ValueError, subprocess.CalledProcessError, KeyboardInterrupt) as error:
        print(f"Stopped. {error or 'Interrupted.'}", file=sys.stderr)
        if args.program_sram:
            print("Preserve board state. Do not retry or start DMA until the operator reviews it.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
