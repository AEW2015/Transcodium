#!/usr/bin/env python3
"""Replay original Sony VCL1 through live PPS, reconstruction and a real slice writer."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys


HERE = Path(__file__).resolve().parent
SURFACE = HERE.parent
LIVE_PPS = SURFACE.parent / "syntax/native_picture/live_pps"
sys.path.insert(0, str(LIVE_PPS))
from replay_live_pps import CANDIDATE, LIVE_RECEIPT, NATIVE, ORACLE, compile_model, digest, packet, require, source_pps, verify_metadata
from stage_au0_live_surface import TOP, decoder_top, driver


PPS_PROOF = LIVE_PPS / "sony-au0-first-vcl-live-pps.json"
WRITER_PROOF = SURFACE / "sony-i420-slice-writers.json"
ADAPTER_PROOF = SURFACE / "au0_publication/sony-au0-vcl1-surface-publication.json"
RESULT = "sony-au0-vcl1-live-surface.json"


def run(args, model, vectors, stock_file, label, gap, data, pps, native_input, baseline):
    out = args.output / f"{label}-gap-{gap}"
    out.mkdir(mode=0o700)
    compressed, pic, log_path = out / "private.au0.h264", out / "private-strip.i420", out / "model.log"
    compressed.write_bytes(data)
    with log_path.open("xb") as log:
        process = subprocess.run([model, vectors, str(gap), pic, compressed, str(native_input["pps_id"]), label,
                                  stock_file], stdout=log, stderr=subprocess.STDOUT, cwd=out, timeout=360)
    lines = log_path.read_text().splitlines()
    require(process.returncode == 0, lines[-1] if lines else "live decoder/writer model returned an error")
    published_pps = verify_metadata(lines, pps)
    require([(key, row["error"]) for key, row in published_pps.items()] == [(2, 0), (3, 0)],
            "live first-slice writer did not use both original PPSs")
    _, surface, codec, writer, commands, responses, peak, error = next(line.split() for line in lines if line.startswith("SURFACE "))
    surface, codec, writer, commands, responses, peak, error = map(int, (surface, codec, writer, commands, responses, peak, error))
    require(0 < codec < surface and 0 < writer <= surface and commands == responses and 1 <= peak <= 8,
            "slice report did not retire behind the real codec and DDR fence")
    result = {"scenario": label, "gap_cycles": gap, "compressed_input_bytes": len(data),
              "compressed_input_sha256": digest(compressed), "model_log_sha256": digest(log_path), "pps": published_pps,
              "successful_publication": not bool(error), "decoder_terminal_accept_cycle": codec,
              "writer_fence_cycle": writer, "publication_cycle": surface, "aligned_writes": commands,
              "retired_responses": responses, "peak_pending_responses": peak}
    if label == "complete":
        _, cycles, macroblocks, samples = lines[-1].split()
        expected = next(row for row in baseline["observations"] if row["scenario"] == "complete" and row["gap_cycles"] == gap)
        require(error == 0 and int(macroblocks) == 3840 and int(samples) == 1474560 and commands == 46080 and
                digest(pic) == expected["stock_i420_strip_sha256"], "complete live decoder/writer output differs from stock")
        result.update(last_pixel_cycle=int(cycles), macroblocks=int(macroblocks), stock_i420_strip_sha256=digest(pic))
    else:
        _, status, admitted, provisional = next(line.split() for line in lines if line.startswith("REJECT "))
        require((int(status), int(admitted), error) == (1, 1, 1) and not pic.exists() and 0 < commands < 46080,
                "truncated VCL did not reject the partial surface after retaining its confirmed writes")
        result.update(decoder_error_status=int(status), accepted_vcl_headers=int(admitted), provisional_pixel_blocks=int(provisional))
    print(out.name, f"publication={surface} codec={codec} DDR={writer} writes={commands} error={error}", flush=True)
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "context", "bypass", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    source, native, sealed, ingress, pps_proof, writer_proof, adapter_proof = (
        json.loads(p.read_text()) for p in (ORACLE, NATIVE, CANDIDATE, LIVE_RECEIPT, PPS_PROOF, WRITER_PROOF, ADAPTER_PROOF)
    )
    require(digest(args.native / NATIVE.name) == digest(NATIVE) == sealed["fresh_native_proof_sha256"] and
            digest(args.context / CANDIDATE.name) == digest(CANDIDATE), "native AU0 or context handoff proof differs")
    vectors, stock = args.native / "private-picture-vectors.txt", args.oracle / "stock.i420"
    require(digest(vectors) == sealed["native_vectors_sha256"] and digest(stock) == source["stock_and_instrumented_i420_sha256"],
            "original decoder or stock pixels changed")
    aid = SURFACE / "au0_publication"
    writer = SURFACE / "avc_uhd_i420_store.sv"
    writer_test = SURFACE / "i420_store_tb.cpp"
    hardware = (writer, aid / "avc_uhd_i420_chunk_adapter.sv", aid / "avc_uhd_au0_surface.sv")
    require(all(digest(p) == adapter_proof["sources_sha256"][p.name] for p in (*hardware, writer_test)) and
            digest(writer) == writer_proof["preserved_single_writer_control"]["source_sha256"][writer.name],
            "sealed writer or block adapter changed")
    vcl = native["native_slice_boundaries"][0]
    tests, info = packet(args, source, vcl)
    pps = source_pps(tests)
    # End the original VCL mid-payload after enough input for several complete row bands.
    tests["truncated-payload"] = tests["complete"][:info["first_rbsp_offset"] + 44000]
    args.output.mkdir(mode=0o700)
    memory_test = writer_test.read_text()
    model, compiled = compile_model(args, sealed, ingress, model_top=TOP, cpp_driver=lambda text: driver(text, memory_test),
                                    pps_top=decoder_top, extra_sources=(*hardware, HERE / f"{TOP}.sv"))
    for name, expected in pps_proof["source_sha256"].items():
        if name not in ("sony_au0_live_pps_tb.cpp", "sony_au0_live_pps_tb.sv"):
            require(compiled[name] == expected, f"live PPS/decoder source changed at {name}")
    result = {"schema": "hawkeye-sony-au0-vcl1-live-surface-v1", "physical": False, "joined_live_decoder": True,
              "native_au": 0, "native_vcl": 1, "original_positive_terminate": pps_proof["original_positive_terminate"],
              "prior_live_pps_sha256": digest(PPS_PROOF), "prior_capture_to_writer_sha256": digest(ADAPTER_PROOF),
              "source_sha256": compiled, "observations": []}
    for label, gap in (("complete", 0), ("complete", 3), ("truncated-payload", 0)):
        result["observations"].append(run(args, model, vectors, stock, label, gap, tests[label], pps, info, pps_proof))
        (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
