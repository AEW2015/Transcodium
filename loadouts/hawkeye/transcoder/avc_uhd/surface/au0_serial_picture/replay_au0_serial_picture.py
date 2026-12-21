#!/usr/bin/env python3
"""Replay untouched original Sony AU0 through one live decoder and the picture fence."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
SURFACE = HERE.parent
PPS = SURFACE.parent / "syntax/native_picture/live_pps"
sys.path[:0] = [str(PPS), str(SURFACE / "au0_live_publication"), str(SURFACE / "au0_picture_fence")]
from replay_live_pps import CANDIDATE, LIVE_RECEIPT, NATIVE, ORACLE, START_CODE, compile_model, digest, packet, require, source_pps, verify_metadata
from stage_au0_live_surface import decoder_top
from stage_au0_ingress import change
from replay_au0_picture_surface import DRIVER, EARLIER, FRAME_BYTES, check_resources, stage_driver as picture_driver


TOP = "sony_au0_serial_picture_tb"
FENCE_RTL = SURFACE / "au0_picture_fence/avc_uhd_au0_picture_surface.sv"
FENCE_PROOF = SURFACE / "au0_picture_fence/sony-au0-picture-surface-fence.json"
VCL1_PROOF = SURFACE / "au0_live_publication/sony-au0-vcl1-live-surface.json"
BENCH = HERE / f"{TOP}.sv"
INC = HERE / "serial_picture_replay.inc"
RESULT = "sony-au0-serial-picture-live.json"


def serial_driver(source):
    prefix = source[:source.index("class Surface")].replace("Vsony_native_row_pixels_tb", f"V{TOP}")
    prefix = change(prefix, "#include <cstdint>\n", "#include <cstdint>\n#include <deque>\n#include <iterator>\n#include <optional>\n")
    writer = picture_driver(DRIVER).replace("Vavc_uhd_au0_picture_surface", f"V{TOP}")
    writer = writer[writer.index("constexpr unsigned width"):writer.index('#include "picture_replay.inc"')]
    first = writer.index("void require(")
    last = writer.index("void tick(", first)
    writer = writer[:first] + writer[last:]
    writer = change(writer, "    std::vector<bool> written", "    Picture received = Picture(frame_bytes);\n    std::vector<bool> written")
    writer = change(writer, "            require(actual == picture[offset + byte],",
                    "            received[offset + byte] = actual;\n            require(actual == picture[offset + byte],")
    return prefix + writer + '#include "serial_picture_replay.inc"\n'


def verify_packet(annexb, native):
    data = annexb.read_bytes()
    starts = list(START_CODE.finditer(data))
    idrs = [index for index, start in enumerate(starts) if data[start.end()] & 31 == 5]
    require(len(idrs) == len(native) == 8, "expected exactly eight original Sony IDR NALs")
    for index, expected in zip(idrs, native, strict=True):
        start = starts[index]
        finish = starts[index + 1].start() if index + 1 < len(starts) else len(data)
        rbsp = data[start.end() + 1:finish].replace(b"\x00\x00\x03", b"\x00\x00")
        require(len(rbsp) == expected["rbsp_bytes"] and sha256(rbsp).hexdigest() == expected["rbsp_sha256"],
                f"original IDR RBSP differs at MB {expected['first_mb']}")


def verify(lines, native, pps, annexb, output, stock_sha):
    metadata = verify_metadata(lines, pps)
    require([(key, row["error"]) for key, row in metadata.items()] == [(2, 0), (3, 0)], "Sony live PPS receipt differs")
    headers = [list(map(int, row.split()[1:])) for row in lines if row.startswith("HEADER ")]
    terminals = [list(map(int, row.split()[1:])) for row in lines if row.startswith("SLICE ")]
    observations = []
    for index, (header, status, expected) in enumerate(zip(headers, terminals, native, strict=True)):
        lane, first, end, macroblocks, bits, rng, offset, header_cycle, accepted = status
        require(header[:3] == [index, first, 3] and header[-1] == header_cycle and header_cycle < accepted and
                (lane, first, end, macroblocks, bits, rng, offset) ==
                (index, expected["first_mb"], expected["actual_end_mb"], expected["macroblocks"],
                 expected["ending_cabac_bits"], expected["ending_range"], expected["ending_offset"]),
                "original slice live completion sequence differs")
        observations.append({"vcl": index + 1, "pps": header[2], "slice_qp": header[3], "cabac_start_byte": header[4],
                             "first_mb": first, "positive_terminal_mb": end, "macroblocks": macroblocks,
                             "terminal_cabac_state": [bits, rng, offset, 1], "header_cycle": header_cycle,
                             "positive_terminal_accept_cycle": accepted, "header_to_terminal_cycles": accepted - header_cycle})
    line, = [row for row in lines if row.startswith("PICTURE ")]
    cycle, sent, slices, mbs, samples, writes, peak, last_b, last_codec = map(int, line.split()[1:])
    require((sent, slices, mbs, samples, writes) == (annexb.stat().st_size, 8, 32400, FRAME_BYTES, FRAME_BYTES // 32) and
            0 < peak <= 64 and cycle > max(last_b, last_codec) and output.stat().st_size == FRAME_BYTES and digest(output) == stock_sha,
            "joined AU0 receipt does not match the original packet and stock DDR raster")
    return {"pps": metadata, "slices": observations, "publication_cycle": cycle, "last_ddr_b_cycle": last_b,
            "last_decoder_completion_cycle": last_codec, "matched_ddr_writes_and_responses": writes,
            "reconstructed_i420_bytes": samples, "reconstructed_i420_sha256": stock_sha, "peak_pending_b": peak}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "context", "bypass", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--gap", type=int, choices=(0, 3), default=0)
    args = parser.parse_args()
    source, native, sealed, ingress, fence, vcl1 = (
        json.loads(path.read_text()) for path in (ORACLE, NATIVE, CANDIDATE, LIVE_RECEIPT, FENCE_PROOF, VCL1_PROOF))
    require(digest(args.native / NATIVE.name) == digest(NATIVE) == sealed["fresh_native_proof_sha256"] and
            digest(args.context / CANDIDATE.name) == digest(CANDIDATE), "native AU0 or context handoff receipt changed")
    require(all(digest(path) == fence["sources_sha256"][path.name] for path in (*EARLIER, DRIVER, FENCE_RTL)),
            "sealed picture-fence hardware or memory model changed")
    vectors = args.native / "private-picture-vectors.txt"
    annexb, stock = (args.oracle / name for name in ("au0.h264", "stock.i420"))
    stock_sha = source["stock_and_instrumented_i420_sha256"]
    require(digest(vectors) == sealed["native_vectors_sha256"] and digest(stock) == stock_sha and
            digest(annexb) == source["annexb_sha256"], "original Sony bytes, vectors, or stock surface changed")
    inventory = native["native_slice_boundaries"]
    verify_packet(annexb, inventory)
    tests, _ = packet(args, source, inventory[0])
    pps = source_pps(tests)

    args.output.mkdir(mode=0o700)
    check_resources(args.output)
    shutil.copyfile(INC, args.output / INC.name)
    model, compiled = compile_model(args, sealed, ingress, model_top=TOP, cpp_driver=serial_driver,
                                    pps_top=decoder_top, extra_sources=(*EARLIER, FENCE_RTL, BENCH))
    require(all(compiled[name] == expected for name, expected in vcl1["source_sha256"].items()
                if not name.endswith(".cpp") and name != "sony_au0_live_surface_tb.sv"),
            "the original live decoder or per-slice writer changed")
    pixels = args.output / "private-ddr-i420.raw"
    path = args.output / "serial-live.log"
    with path.open("xb") as log:
        run = subprocess.run([model, vectors, annexb, stock, pixels, str(args.gap)], cwd=args.output,
                             stdout=log, stderr=subprocess.STDOUT, timeout=900)
    lines = path.read_text().splitlines()
    require(run.returncode == 0, lines[-1] if lines else "live joined picture failed before the first source event")
    observed = verify(lines, inventory, pps, annexb, pixels, stock_sha)
    result = {"schema": "hawkeye-sony-au0-serial-live-picture-v1", "physical": False,
              "access_unit": 0, "native_pts": source["native_pts"], "one_decoder_instance": True,
              "decoder_reset_between_slices": False, "feed_entire_original_annexb": True,
              "input_annexb_sha256": digest(annexb), "native_vectors_sha256": digest(vectors),
              "stock_i420_sha256": stock_sha, "ready_valid_gap": args.gap, "modeled_ddr_stalls": True,
              "prior_first_vcl_sha256": digest(VCL1_PROOF), "prior_picture_fence_sha256": digest(FENCE_PROOF),
              "sources_sha256": {**compiled, INC.name: digest(INC), Path(__file__).name: digest(Path(__file__))},
              "replay_log_sha256": digest(path), "observed": observed}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
    print(next(line for line in lines if line.startswith("PICTURE ")))


if __name__ == "__main__":
    main()
