#!/usr/bin/env python3
"""Verify serial PPS scaling-list RTL against FFmpeg's trace of both Sony PPSs."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


LEAF = Path(__file__).resolve().parent
START = b"\x00\x00\x00\x01"
EPB = re.compile(rb"\x00\x00\x03(?=[\x00-\x03])")
TRACE = re.compile(r"\[trace_headers @ [^\]]+\] (.*)")
FIELD = re.compile(r"\s*(\d+)\s+(\S+)\s+([01]+)\s+=\s+(-?\d+)$")
LIST_SIZES = (16,) * 6 + (64,) * 2


def zigzag(size):
    order = []
    for diagonal in range(2 * size - 1):
        rows = range(max(0, diagonal - size + 1), min(size, diagonal + 1))
        if diagonal % 2 == 0:
            rows = reversed(rows)
        order.extend(size * row + diagonal - row for row in rows)
    return order


def expand(deltas, size):
    values = []
    last = 8
    for delta in deltas:
        next_value = (last + delta) % 256
        if not next_value:
            if not values:
                raise ValueError("unexpected default scaling list")
            values.extend([last] * (size - len(values)))
            break
        values.append(next_value)
        last = next_value
    if len(values) != size:
        raise ValueError(f"scaling list has {len(values)} weights, expected {size}")
    return values


def raster_rows(lists):
    rows = []
    for index, values in enumerate(lists):
        raster = zigzag(4 if index < 6 else 8)
        rows.extend((index, scan, raster[scan], weight) for scan, weight in enumerate(values))
    return rows


def scaling_trace(fields):
    pps_id = next(value for _, name, _, value in fields if name == "pic_parameter_set_id")
    tail = next(bit for bit, name, _, _ in fields if name == "second_chroma_qp_index_offset")
    flags = [bit for bit, name, _, value in fields if name.startswith("pic_scaling_list_present_flag[") and value == 1]
    if len(flags) != 8:
        raise ValueError(f"PPS {pps_id} does not contain eight explicit scaling lists")
    matrices = []
    for start, end, size in zip(flags, flags[1:] + [tail], LIST_SIZES, strict=True):
        positions = [(bit, name, width, value) for bit, name, width, value in fields if start < bit < end]
        if any(name != f"delta_scale[{index}]" for index, (_, name, _, _) in enumerate(positions)):
            raise ValueError(f"unexpected scaling-list trace in PPS {pps_id}")
        if 1 + sum(width for _, _, width, _ in positions) != end - start:
            raise ValueError(f"scaling-list bit counts differ from FFmpeg offsets in PPS {pps_id}")
        matrices.append(expand([value for _, _, _, value in positions], size))
    return pps_id, flags[0] - 8, tail - 8, raster_rows(matrices)


def expected_from_trace(path):
    observed = {}
    fields = None

    def save(record):
        pps_id, start, end, rows = scaling_trace(record)
        value = (start, end, rows)
        if observed.setdefault(pps_id, value) != value:
            raise ValueError(f"trace for PPS {pps_id} changed between IDRs")

    with path.open() as logfile:
        for line in logfile:
            trace = TRACE.search(line)
            if trace is None:
                continue
            msg = trace[1]
            if msg == "Picture Parameter Set":
                if fields is not None:
                    save(fields)
                fields = []
            elif fields is not None and (field := FIELD.fullmatch(msg)):
                fields.append((int(field[1]), field[2], len(field[3]), int(field[4])))
            elif fields is not None:
                save(fields)
                fields = None
    if fields is not None:
        save(fields)
    if set(observed) != {2, 3}:
        raise ValueError("expected FFmpeg trace for Sony PPS IDs 2 and 3")
    return observed


def raw_pps(fixture):
    manifest = json.loads((fixture / "packet_manifest.json").read_text())
    observed = {}
    with (fixture / manifest["payload_filename"]).open("rb") as stream:
        for record in manifest["packets"]:
            packet = stream.read(record["annexb_bytes"])
            if sha256(packet).hexdigest() != record["annexb_sha256"]:
                raise ValueError("original prepared AU differs from its manifest")
            if not record["idr"]:
                continue
            for nal in packet.split(START)[1:]:
                if nal[0] & 31 == 8:
                    rbsp = EPB.sub(b"\x00\x00", nal[1:])
                    bits = "".join(f"{byte:08b}" for byte in rbsp)
                    leading_zeros = bits.index("1")
                    pps_id = int(bits[leading_zeros:2 * leading_zeros + 1], 2) - 1
                    if observed.setdefault(pps_id, (rbsp, bits)) != (rbsp, bits):
                        raise ValueError(f"raw Sony PPS {pps_id} changed between IDRs")
        if stream.read(1):
            raise ValueError("unexpected bytes after the last AU")
    if set(observed) != {2, 3}:
        raise ValueError("expected raw Sony PPS IDs 2 and 3")
    return observed


def signed_golomb(value):
    code_num = 2 * value - 1 if value > 0 else -2 * value
    word = f"{code_num + 1:b}"
    return "0" * (len(word) - 1) + word


def directed_cases():
    deltas = [[-9, 2, -1], [-128, 127, 1, -8]] + [[1] * size for size in LIST_SIZES[2:]]
    bits = "".join("1" + "".join(map(signed_golomb, items)) for items in deltas)
    matrix = raster_rows([expand(items, size) for items, size in zip(deltas, LIST_SIZES, strict=True)])
    starts_with_default = "1" + signed_golomb(-8)
    too_large = "1" + signed_golomb(128)
    too_small = "1" + signed_golomb(-129)
    return [
        ("wrap-repeat", 0, len(bits), bits, matrix),
        ("missing-list", 2, 1, "0", []),
        ("default-list", 3, len(starts_with_default), starts_with_default, []),
        ("positive-overflow", 4, len(too_large), too_large, []),
        ("negative-overflow", 4, len(too_small), too_small, []),
        ("overlong-prefix", 4, 10, "1" + "0" * 9, []),
        ("truncated-delta", 1, 3, "101", []),
    ]


def build(output, executable):
    found = shutil.which(executable)
    if found is None:
        raise ValueError(f"cannot find Verilator {executable}")
    verilator = Path(found).absolute()
    env = os.environ.copy()
    root = verilator.parent.parent / "share/verilator"
    if root.is_dir() and verilator.with_name("verilator_bin").is_file():
        env.update(VERILATOR_ROOT=str(root), VERILATOR_BIN="../../bin/verilator_bin")
    command = [str(verilator), "--cc", "--exe", "--build", "--Wall", "-j", "2",
               "--top-module", "avc_pps_scaling_lists", "--Mdir", str(output / "obj"),
               str(LEAF / "avc_pps_scaling_lists.sv"), str(LEAF / "scaling_lists_tb.cpp")]
    with (output / "build.log").open("w") as log:
        subprocess.run(command, check=True, env=env, stdout=log, stderr=subprocess.STDOUT)
    return output / "obj/Vavc_pps_scaling_lists"


def verify(fixture, trace, output, verilator):
    vectors = directed_cases()
    pps = {}
    expected = expected_from_trace(trace)
    for pps_id, (rbsp, bits) in sorted(raw_pps(fixture).items()):
        start, end, rows = expected[pps_id]
        # Retain the rest of the PPS to detect reading into the next syntax field.
        vectors.append((f"sony-pps-{pps_id}", 0, end - start, bits[start:], rows))
        scan_weights = bytes(row[3] for row in rows)
        raster_weights = bytes(row[3] for row in sorted(rows, key=lambda row: (row[0], row[2])))
        pps[pps_id] = {"rbsp_sha256": sha256(rbsp).hexdigest(), "start_rbsp_bit": start,
                       "consumed_scaling_bits": end - start, "weights": len(rows),
                       "scan_sha256": sha256(scan_weights).hexdigest(),
                       "raster_sha256": sha256(raster_weights).hexdigest()}
    output.mkdir(mode=0o700)
    vector_file = output / "vectors.txt"
    with vector_file.open("w") as out:
        for label, error, consumed, bits, rows in vectors:
            print(label, error, consumed, len(rows), bits, file=out)
            for row in rows:
                print(*row, file=out)
    binary = build(output, verilator)
    subprocess.run([str(binary), str(vector_file)], check=True)
    receipt = {"pps": pps, "directed_cases": len(vectors) - len(pps), "result": "PASS"}
    (output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path, help="directory from prepare_native_avc.py")
    parser.add_argument("trace", type=Path, help="ffmpeg-trace.log from verify_ingress.py")
    parser.add_argument("output", type=Path, help="new private output directory")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    try:
        verify(args.fixture.resolve(), args.trace.resolve(), args.output.resolve(), args.verilator)
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
