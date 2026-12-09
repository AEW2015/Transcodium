#!/usr/bin/env python3
"""Isolate native AU4 scalar prediction stalls from packed reference service."""

from argparse import ArgumentParser
import json
from pathlib import Path

from replay_au4_packed_reference import HERE, build, change, digest, replay, require, stage_driver, stage_top, verified_inputs


BASELINE = HERE / "sony-b-au4-packed-reference-rtl.json"
SCHEDULES = (
    ("prediction-stalls-only", 0, 3, 0, False),
    ("reference-stalls-only", 0, 0, 3, False),
    ("syntax-and-reference-stalls", 3, 0, 3, False),
    ("ordered-refills", 0, 0, 0, True),
)
WIDE_SCHEDULES = (
    ("zero-gaps", 0, 0, 0, False),
    ("three-cycle-gaps", 3, 3, 3, False),
    ("ordered-refills", 0, 0, 0, True),
    ("ordered-refills-with-syntax-stalls", 3, 0, 0, True),
)
RECON_PROOF = HERE.parent / "p_native_packed_credits/sony-native-p-vcl0-credits4.json"
RECON = "avc_uhd_inter_packed_reconstruct_worker.sv"
SPARSE_PROOF = HERE.parent / "p_native_packed_sparse_residual/sony-native-p-picture-sparse-residual.json"
SPARSE_CHROMA = "avc_uhd_p_sparse_chroma_reconstruct.sv"


def schedule_driver(source):
    source = stage_driver(source)
    source = change(source, "const NativeCase& sample, unsigned gap) {\n        start(sample, gap);",
                    "const NativeCase& sample, unsigned gap, unsigned prediction_gap,\n"
                    "                                    unsigned reference_gap, bool ordered_refills) {\n        start(sample, gap);")
    source = change(source, "            dut.fetch_ready = pending.size() < 4 && cycle % (gap + 1) == 0;",
                    "            dut.fetch_ready = pending.size() < 4 &&\n"
                    "                              (ordered_refills ? cycle % 7 >= 2 : cycle % (reference_gap + 1) == 0);")
    source = change(source, "            dut.out_ready = cycle % (gap + 1) == gap;",
                    "            dut.out_ready = cycle % (prediction_gap + 1) == prediction_gap;")
    source = change(source, "                pending.push_back({address, cycle + 1 + (gap ? fetches % (gap + 1) : 0)});",
                    "                const unsigned latency = ordered_refills ? 9 + cycle % 5 : 1 + fetches % (reference_gap + 1);\n"
                    "                pending.push_back({address, cycle + latency});")
    source = change(source, '    check(argc == 8, "expected native AU4 inputs, stall schedule, first VCL count and output I420");',
                    '    check(argc == 11, "expected native AU4 inputs and independent prediction and reference timing");\n'
                    "    const unsigned prediction_gap = std::stoul(argv[8]), reference_gap = std::stoul(argv[9]);\n"
                    "    const bool ordered_refills = std::stoul(argv[10]) != 0;")
    return change(source, "dut.predict(refs, sample, gap)", "dut.predict(refs, sample, gap, prediction_gap, reference_gap, ordered_refills)")


def wide_top(source):
    source = stage_top(source)
    source = change(source, "    output logic [7:0] out_pixel,", "    output logic [3:0][7:0] out_pixels,")
    begin = source.index("    logic packed_valid, packed_ready, packed_last, packed_error;")
    end = source.index("    avc_uhd_inter_p_packed_predict #", begin)
    source = source[:begin] + """    logic [1:0] packed_shape;
    assign packed_shape = motion_split_8x8 ? 2'd3 : motion_split_16x8 ? 2'd2 : {1'b0, motion_split_8x16};

""" + source[end:]
    source = change(source, """        .out_valid(packed_valid), .out_ready(packed_ready), .out_plane(packed_plane), .out_x(packed_x), .out_y(packed_y),
        .out_pixels(packed_pixels), .out_last(packed_last), .out_error(packed_error)""",
                    "        .out_valid, .out_ready(out_ready && recon_prediction_ready), .out_plane, .out_x, .out_y,\n"
                    "        .out_pixels, .out_last, .out_error")
    source = change(source, "    avc_uhd_inter_transform8_reconstruct reconstruct (",
                    "    avc_uhd_inter_packed_reconstruct_worker reconstruct (")
    return change(source, ".prediction_pixel(out_pixel),", ".prediction_pixels(out_pixels),")


def wide_driver(source):
    source = schedule_driver(source)
    return change(source, """                      dut.out_last == (pos + 1 == expected.size()), "output position or final marker differs");
                if (dut.out_pixel != expected[pos])
                    throw std::runtime_error("stock pre-residual prediction value differs at flattened sample " +
                                             std::to_string(pos));
                if (dut.out_ready) ++pos;""", """                      dut.out_last == (pos + 4 == expected.size()), "packed output position or final marker differs");
                for (unsigned lane = 0; lane < 4; ++lane) {
                    if (uint8_t(dut.out_pixels >> (8 * lane)) != expected[pos + lane])
                        throw std::runtime_error("stock packed prediction differs at flattened sample " + std::to_string(pos + lane));
                }
                if (dut.out_ready) pos += 4;""")


def sparse_top(source):
    source = wide_top(source)
    source = change(source, ".coefficient_valid(block_valid && block_ready), .coefficient_ready(recon_coefficient_ready),",
                    ".coefficient_valid(block_valid && block_ready), .coefficient_coded(block_coded),\n"
                    "        .coefficient_ready(recon_coefficient_ready),")
    return change(source, ".out_last(recon_last), .out_error(recon_error)",
                  ".out_last(recon_last), .out_error(recon_error), .luma8_prediction_copy(), .luma8_scale_issue(),\n"
                  "        .chroma_ac_bypass(), .chroma_dc_skips()")


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    reconstruction = parser.add_mutually_exclusive_group()
    local_path = lambda value: Path(value).resolve()
    reconstruction.add_argument("--packed-reconstruction", type=local_path,
                                help="archived exact packed residual worker from p-native-credits4-vcl0-v1")
    reconstruction.add_argument("--sparse-reconstruction", type=local_path,
                                help="archived exact sparse worker and chroma from p-native-sparse-residual-picture-v2")
    args = parser.parse_args()
    control, source, donor = verified_inputs(args)
    baseline = json.loads(BASELINE.read_text())
    require(baseline["observations"][0]["gap_cycles"] == 0 and baseline["observations"][1]["gap_cycles"] == 3,
            "expected both exact packed restart controls")
    args.output.mkdir(mode=0o700)
    selected = args.packed_reconstruction or args.sparse_reconstruction
    if selected:
        proof = SPARSE_PROOF if args.sparse_reconstruction else RECON_PROOF
        files = (RECON, SPARSE_CHROMA) if args.sparse_reconstruction else (RECON,)
        expected = json.loads(proof.read_text())["compiled_sources_sha256"]
        workers = tuple(selected / name for name in files)
        require(all(digest(worker) == expected[worker.name] for worker in workers),
                "packed residual sources differ from the proven native AU3 sources")
        top = sparse_top if args.sparse_reconstruction else wide_top
        model, files = build(args, control, donor, driver=wide_driver, top=top, extra_sources=workers)
        schedules = WIDE_SCHEDULES
    else:
        model, files = build(args, control, donor, driver=schedule_driver)
        schedules = SCHEDULES
    still = baseline["observations"][0]["second_vcl_cycles"]
    result = {"scope": "Controlled original Sony AU4 packed-read, prediction and syntax stall schedules",
              "physical": False, "control_sha256": digest(BASELINE), "compiled_sources_sha256": files,
              "prediction_lanes": 4 if selected else 1, "sparse_residual": bool(args.sparse_reconstruction),
              "build_resources": (args.output / "rtl-build-resources.txt").read_text().strip(),
              "scalar_three_gap_minimum_prediction_cycles_vcl2": (383 * 4 + 1) * 4080,
              "results": {}}
    for name, syntax, prediction, memory, ordered in schedules:
        observed = replay(args, model, control, source, syntax, label=name, memory_args=(str(prediction), str(memory), str(int(ordered))))
        observed.update(syntax_gaps=syntax, prediction_gaps=prediction, reference_gaps=memory, ordered_refills=ordered,
                        second_vcl_cycles_over_unstalled=observed["second_vcl_cycles"] - still)
        if ordered:
            require(observed["peak_reference_credits"] == 4, "long ordered-refill schedule did not exercise all proven credits")
        result["results"][name] = observed
        (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(f"{name}: VCL2 {observed['second_vcl_cycles']:,} cycles, peak {observed['peak_reference_credits']} reference beats", flush=True)


if __name__ == "__main__":
    main()
