#!/usr/bin/env python3
"""Validate the restricted AVC IDR/P decoder, reference reads and publication fence."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from avc_dc_reference import Bits, FRAME_BYTES
from generate_avc_headers import generate, nal, signed, unsigned
from replay_avc_low_delay import access_unit, blocks
from replay_avc_pcm_decode import access_units
from replay_prores import digest, save_json


def oversized_skip():
    bits = Bits("")
    bits.append(unsigned(0) + unsigned(5) + unsigned(0) + "0001" + "000" + signed(0) + unsigned(1))
    bits.append(unsigned(8161) + "1")
    bits.align()
    return bytes(nal(0x09, b"\x30") + nal(0x41, bits.data))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("encoder", type=Path, help="Completed replay_avc_low_delay.py run")
    parser.add_argument("--verilator", type=Path, required=True)
    parser.add_argument("--replay-only", action="store_true", help="Write only the decoded AUs from the captured stream")
    parser.add_argument("--unsupported", type=Path, action="append", default=[],
                        help="Independently qualified Annex B AVC stream whose AUs must be rejected")
    args = parser.parse_args()
    out, encoder, verilator = (item.resolve() for item in (args.out, args.encoder, args.verilator))
    out.mkdir(parents=True)
    reference = (encoder / "decoded.i420").read_bytes()
    metadata = json.loads((encoder / "result.json").read_text())
    expected = [f for f in metadata["frames"] if f["published"]]
    captures = access_units((encoder / "capture.h264").read_bytes())
    if len(captures) < 3 or len(captures) != len(expected) or len(reference) != FRAME_BYTES * len(captures):
        raise ValueError("The run must include at least three independently decoded pictures and their access units")
    if args.replay_only and args.unsupported:
        parser.error("Unsupported stream checks require the directed decoder replay")
    jobs = []

    def append(label, packet, *, predicted=False, status=0, provisional=True, success=True,
               oracle_index=None, skip_blocks=None):
        jobs.append({"case": label, "payload": packet, "predicted": predicted, "status": status,
                     "provisional": provisional, "fenced": success, "oracle_index": oracle_index,
                     "expected_reference_samples": None if skip_blocks is None else skip_blocks * 384})

    if not args.replay_only:
        first_p = next((packet for packet, entry in zip(captures, expected, strict=True) if entry["slice"] == "P"), None)
        if first_p is None:
            raise ValueError("The directed decoder checks require a captured P slice")
        append("p-without-reference", first_p, predicted=True, status=0x25, provisional=False, success=False)
    for i, (packet, entry) in enumerate(zip(captures, expected, strict=True)):
        append(f"independent-decoder-picture-{i}", packet, predicted=entry["slice"] == "P", oracle_index=i,
               skip_blocks=entry["skipped_macroblocks"])

    if not args.replay_only:
        first, changed = blocks(reference[:FRAME_BYTES]), blocks(reference[2 * FRAME_BYTES:3 * FRAME_BYTES])
        changed[10, 7] ^= 32
        good_p, skip = access_unit(changed, first, 1, 0)
        retry, retry_skips = access_unit(first, first, 1, 0)
        wrong_number, _ = access_unit(changed, first, 2, 0)
        for label, payload, status, provisional, reads in (
            ("wrong-frame-number", wrong_number, 0x20, False, 0),
            ("oversized-skip-run", oversized_skip(), 0x26, False, 0),
            ("truncated-after-pixel-writes", good_p[:-1], 0x23, True, None),
            ("trailing-byte-after-rbsp", good_p + b"\xff", 0x24, True, skip),
        ):
            append(f"idr-before-{label}", captures[0], oracle_index=0, skip_blocks=0)
            append(label, payload, predicted=True, status=status, provisional=provisional, success=False, skip_blocks=reads)
            append(f"reference-retry-after-{label}", retry, predicted=True, oracle_index=0, skip_blocks=retry_skips)
        append("idr-before-failed-write", captures[0], oracle_index=0, skip_blocks=0)
        append("p-write-fence-rejection", good_p, predicted=True, success=False, skip_blocks=skip)
        append("p-after-failed-write", good_p, predicted=True, status=0x25, provisional=False, success=False, skip_blocks=0)
        append("idr-after-failed-write", captures[0], oracle_index=0, skip_blocks=0)
        for i, fixture in enumerate(args.unsupported):
            for sequence, packet in enumerate(access_units(fixture.read_bytes())):
                label = f"unsupported-{i}-{sequence}"
                nal_types = {item[0] & 31 for item in re.split(rb"\x00\x00(?:\x00)?\x01", packet) if item}
                if not nal_types.intersection((1, 5)):
                    raise ValueError(f"Expected a coded picture in {fixture} access unit {sequence}")
                is_idr = 5 in nal_types
                append(f"idr-before-{label}", captures[0], oracle_index=0, skip_blocks=0)
                append(label, packet, predicted=not is_idr, status=0x20, provisional=False, success=False, skip_blocks=0)
                append(f"reference-retry-after-{label}", retry, predicted=True, oracle_index=0, skip_blocks=retry_skips)

    work = out / "jobs.txt"
    with work.open("w") as listing, (out / "expected.i420").open("wb") as oracle:
        for job in jobs:
            path = out / f"{job['case']}.h264"
            path.write_bytes(job["payload"])
            print(path.name, job["status"], int(job["provisional"]), int(job["predicted"]), int(job["fenced"]),
                  file=listing)
            if job["oracle_index"] is not None:
                start = job["oracle_index"] * FRAME_BYTES
                oracle.write(reference[start:start + FRAME_BYTES])

    here = Path(__file__).resolve().parent
    generate(out / "avc_intra_pcm_headers.svh")
    tool_env = dict(os.environ)
    share = verilator.parents[1] / "share/verilator"
    if share.is_dir():
        tool_env.setdefault("VERILATOR_ROOT", str(share))
        tool_env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    obj = out / "obj"
    compile_rtl = [verilator, "--assert", "--cc", "--exe", "--build", "-j", "1", "--Mdir", obj,
                   "--top-module", "avc_low_delay_decode1080", f"-I{out}", f"-I{here}", "-CFLAGS", "-DAVC_LOW_DELAY",
                   here / "avc_intra_pcm_decode1080.sv", here / "avc_low_delay_decode1080.sv",
                   here / "avc_intra_pcm_decode_tb.cpp"]
    with (out / "build.log").open("wb") as log:
        subprocess.run(compile_rtl, env=tool_env, stdout=log, stderr=subprocess.STDOUT, check=True)
    capture = out / "rtl-decoded.i420"
    rtl = [obj / "Vavc_low_delay_decode1080", work, capture]
    trace = out / "trace.tsv"
    with trace.open("wb") as log:
        subprocess.run(rtl, stdout=log, cwd=out, check=True, timeout=600)
    if digest(capture) != digest(out / "expected.i420"):
        raise ValueError("Published AVC surfaces differ from the independent decoder")
    rows = [tuple(map(int, row.split())) for row in trace.read_text().splitlines()]
    for sequence, (job, row) in enumerate(zip(jobs, rows, strict=True)):
        index, status, received, pixels, cycles, reads, committed = row
        if (index, status, received, bool(pixels), bool(committed)) != (
            sequence, job["status"], len(job["payload"]), job["provisional"], job["fenced"],
        ) or job["expected_reference_samples"] not in (None, reads):
            raise ValueError(f"Scoreboard disagreed at {job['case']}: {row}")
        job.pop("payload")
        job.update(input_bytes=received, provisional_samples=pixels, reference_samples=reads, cycles=cycles)
    save_json(out / "result.json", {
        "scope": "Progressive 1080p Constrained Baseline IDR PCM and one-reference P-Skip/PCM",
        "encoder_capture_sha256": digest(encoder / "capture.h264"), "combined_visible_sha256": digest(capture),
        "unsupported_annexb_sha256": {str(fixture.resolve()): digest(fixture) for fixture in args.unsupported},
        "jobs": jobs, "commands": [list(map(str, cmd)) for cmd in (compile_rtl, rtl)],
    })


if __name__ == "__main__":
    main()
