#!/usr/bin/env python3
"""Replay the same two native AU4 slices with the proven four-credit packed reader."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path
import runpy
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[2]
CONTROL_NAME = "sony-b-au4-vcl-restart-rtl.json"
SOURCE_NAME = "sony-b-au4-vcl2-source.json"
PACKED_PROOF = "qpel-p-reference-credits4-replay.json"
TOP = "sony_b_intra_tb"
PACKED_RTL = ("avc_uhd_inter_p_group_requests.sv", "avc_uhd_qpel_luma4.sv", "avc_uhd_qpel_chroma4.sv",
              "avc_uhd_inter_p_packed_predict.sv", "avc_uhd_qpel_reference_window.sv")
VECTORS = "private-au4-vcl1-vcl2-vectors.txt"
COLOCATED = "private-au3-colocated-vcl1-vcl2.txt"
RASTER = "decoded-au4-first-two-vcls.i420"
STOCK = "private-au4-second-vcl-stock.i420"
MB_TAGS = {b"MB0", b"LIVE_DIRECT", b"FIRST_ROW_MB"}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def change(source, old, new):
    require(source.count(old) == 1, f"sealed source anchor changed at {old[:100]}")
    return source.replace(old, new)


def stage_top(source):
    source = change(source, "input logic [7:0] fetch_response_pixel,", "input logic [255:0] fetch_response_data,")
    begin = source.index("    avc_uhd_inter_p_grid_predict predictor (")
    end = source.index("    avc_uhd_inter_transform8_reconstruct reconstruct (", begin)
    return source[:begin] + """    logic packed_valid, packed_ready, packed_last, packed_error;
    logic [1:0] packed_plane, packed_shape, sample_lane;
    logic [3:0] packed_x, packed_y;
    logic [3:0][7:0] packed_pixels;
    logic sample_ready, final_lane;
    assign packed_shape = motion_split_8x8 ? 2'd3 : motion_split_16x8 ? 2'd2 : {1'b0, motion_split_8x16};
    assign sample_ready = out_ready && recon_prediction_ready;
    assign final_lane = sample_lane == 2'd3 || packed_error;
    assign packed_ready = sample_ready && final_lane;
    // Retain each four-pixel group until the existing scalar residual worker has consumed it.
    assign out_valid = packed_valid;
    assign out_plane = packed_plane;
    assign out_x = packed_x + {2'b0, sample_lane};
    assign out_y = packed_y;
    assign out_pixel = packed_pixels[sample_lane];
    assign out_last = packed_last && final_lane;
    assign out_error = packed_error;

    always_ff @(posedge clk) begin
        if (reset) sample_lane <= 0;
        else if (out_valid && sample_ready) sample_lane <= final_lane ? 2'd0 : sample_lane + 1'b1;
    end

    avc_uhd_inter_p_packed_predict #(.SELECTIVE_TAPS(1'b1), .MAX_OUTSTANDING(4)) predictor (
        .clk, .reset, .invalidate_valid(1'b0), .invalidate_ready(),
        .start_valid(accept_mvd && mvd_valid && !mvd_error && recon_start_ready), .start_ready(predictor_ready),
        .reference_handle(motion_reference), .origin_x({macroblock_x, 4'b0}), .origin_y({macroblock_y, 4'b0}),
        .partition_shape(packed_shape), .motion_x_qpel({fourth_mv_x, third_mv_x, second_mv_x, mv_x}),
        .motion_y_qpel({fourth_mv_y, third_mv_y, second_mv_y, mv_y}),
        .fetch_valid, .fetch_ready, .fetch_handle, .fetch_plane, .fetch_x, .fetch_y,
        .fetch_response_valid, .fetch_response_ready, .fetch_response_data, .fetch_response_error,
        .out_valid(packed_valid), .out_ready(packed_ready), .out_plane(packed_plane), .out_x(packed_x), .out_y(packed_y),
        .out_pixels(packed_pixels), .out_last(packed_last), .out_error(packed_error)
    );
""" + source[end:]


def stage_driver(source):
    source = change(source, "#include <cstdint>\n", "#include <cstdint>\n#include <deque>\n")
    begin, end = source.index("struct Footprint {"), source.index('#include "b_intra_case.inc"')
    source = source[:begin] + source[end:]
    source = change(source, "int floor_div(int value, int unit) {\n    return value >= 0 ? value / unit : -((-value + unit - 1) / unit);\n}\n\n", "")
    source = change(source, "    uint64_t model_cycles = 0;", "    uint64_t model_cycles = 0;\n    unsigned peak_reads = 0;")
    source = change(source, "        bool pending = false;\n        unsigned deliver_at = 0, fetches = 0, clamps = 0, tap = 0, pos = 0;",
                    "        struct Beat { unsigned address, due; };\n"
                    "        std::deque<Beat> pending;\n        unsigned fetches = 0, pos = 0;")
    source = change(source, "        uint8_t response_sample = 0;\n", "")
    source = change(source, """            dut.fetch_ready = cycle % (gap + 1) == 0;
            dut.fetch_response_valid = pending && cycle >= deliver_at;
            dut.fetch_response_pixel = response_sample;""", """            dut.fetch_ready = pending.size() < 4 && cycle % (gap + 1) == 0;
            dut.fetch_response_valid = !pending.empty() && cycle >= pending.front().due;
            if (dut.fetch_response_valid) {
                const unsigned address = pending.front().address;
                for (unsigned word = 0; word < 8; ++word) {
                    dut.fetch_response_data[word] = 0;
                    for (unsigned byte = 0; byte < 4; ++byte)
                        dut.fetch_response_data[word] |= uint32_t(references[0][address + 4 * word + byte]) << (8 * byte);
                }
            }""")
    begin = source.index("            const auto model = fetch_model(sample, plane, x, y);")
    end = source.index("                check(dut.out_plane == plane", begin)
    source = source[:begin] + """            if (dut.fetch_response_valid && dut.fetch_response_ready) {
                check(!pending.empty(), "unrequested reference beat retired");
                pending.pop_front();
            }
            if (dut.fetch_valid && dut.fetch_ready) {
                const unsigned read_plane = dut.fetch_plane, read_x = dut.fetch_x, read_y = dut.fetch_y;
                check(pending.size() < 4 && dut.fetch_handle == handle && read_plane < 3 &&
                      read_x % 32 == 0 && read_x + 32 <= width[read_plane] && read_y < height[read_plane],
                      "packed request escaped the original aligned AU0 surface");
                const unsigned address = offset[read_plane] + read_y * width[read_plane] + read_x;
                pending.push_back({address, cycle + 1 + (gap ? fetches % (gap + 1) : 0)});
                peak_reads = std::max(peak_reads, unsigned(pending.size()));
                ++fetches;
            }
            if (dut.out_valid) {
                check(!dut.out_error, "packed prediction retired an error");
""" + source[end:]
    source = change(source, """                if (dut.out_ready) {
                    ++pos;
                    tap = 0;
                }""", "                if (dut.out_ready) ++pos;")
    source = change(source, "        return {fetches, clamps, tail_commits, header_stalls, block_stalls, end_stalls, pixel_stalls};",
                    "        check(pending.empty(), \"reference beat survived macroblock retirement\");\n"
                    "        return {fetches, fetches * 32, tail_commits, header_stalls, block_stalls, end_stalls, pixel_stalls};")
    source = change(source, "    uint64_t cycles() const { return model_cycles; }", """    uint64_t cycles() const { return model_cycles; }
    unsigned peak() const { return peak_reads; }""")
    source = change(source, "    for (unsigned address = 0; address < count; ++address) {", """    for (unsigned address = 0; address < count; ++address) {
        if (address == second_vcl_start) std::cout << "PACKED_FIRST_CYCLES " << dut.cycles() << '\\n';""")
    return change(source, "    std::cout << \"VCL_TOTAL \" << count << ' ' << dut.cycles() << '\\n';",
                  "    std::cout << \"PACKED_PEAK_CREDITS \" << dut.peak() << '\\n';\n"
                  "    std::cout << \"VCL_TOTAL \" << count << ' ' << dut.cycles() << '\\n';")


def source_map(archive, control):
    roots = [archive, *sorted(path for path in archive.parent.iterdir() if path.is_dir())]
    selected = {}
    for name, expected in control["compiled_sources_sha256"].items():
        paths = (*(root / name for root in roots), *AVC.rglob(name))
        actual = next((path for path in paths if path.is_file() and digest(path) == expected), None)
        require(actual is not None, f"missing sealed AU4 compile source {name}")
        selected[name] = actual.resolve()
    return selected


def build(args, control, donor, *, driver=stage_driver, top=stage_top, raster=None, extra_sources=(), source_overrides=(),
          verilator_options=()):
    sources = source_map(args.archive, control)
    for name, operation in ((f"{TOP}.sv", top), (f"{TOP}.cpp", driver), *source_overrides):
        new = args.output / name
        new.write_text(operation(sources[name].read_text()))
        sources[name] = new
    for name in ("b_intra_case.inc", "b_intra_predict.inc", "au4_vcl_raster.inc"):
        new = args.output / name
        if sources[name] == new:
            continue
        if name == "au4_vcl_raster.inc" and raster is not None:
            new.write_text(raster(sources[name].read_text()))
        else:
            shutil.copyfile(sources[name], new)
        sources[name] = new
    del sources["avc_uhd_inter_p_grid_predict.sv"]
    for name in PACKED_RTL:
        path = args.donor / name
        require(digest(path) == donor["source_sha256"][name], f"proven packed source differs at {name}")
        sources[name] = path
    for path in extra_sources:
        require(path.name not in sources, f"new source would replace a sealed dependency: {path.name}")
        sources[path.name] = path
    helper = runpy.run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helper["resolve_tool"](args.verilator)
    env = helper["verilator_environment"](verilator)
    obj = args.output / "obj"
    command = ["/usr/bin/time", "-f", "seconds=%e maxrss_kib=%M", "-o", args.output / "rtl-build-resources.txt",
               verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
               "--output-split", "10000", "--output-split-cfuncs", "1000", "--Mdir", obj, "--top-module", TOP,
               f"-I{AVC / 'cabac'}", *verilator_options, sources["lint.vlt"],
               *(path for path in sources.values() if path.suffix in (".sv", ".cpp"))]
    with (args.output / "rtl-build.log").open("xb") as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=420)
    return obj / f"V{TOP}", {name: digest(path) for name, path in sources.items()}


def functional(lines):
    values = []
    for line in lines:
        fields = line.split()
        if fields[0] in MB_TAGS:
            # Drop changing transport counters and handshake latency. Keep syntax and prediction-check coverage.
            values.append(fields[:6] + fields[8:9])
        elif fields[0] not in {b"VCL_TOTAL", b"PACKED_FIRST_CYCLES", b"PACKED_PEAK_CREDITS"}:
            values.append(fields)
    return values


def replay(args, model, control, source, gap, *, label=None, memory_args=()):
    original = next(item for item in control["observations"] if item["gap_cycles"] == gap)
    baseline = args.archive / f"gap-{gap}"
    out = args.output / (label or f"gap-{gap}")
    out.mkdir()
    log, image = out / "model.log", out / RASTER
    with log.open("xb") as stream:
        result = subprocess.run(["/usr/bin/time", "-f", "seconds=%e maxrss_kib=%M", "-o", out / "resources.txt",
                                 model, args.au0, args.au3, str(gap), args.archive / VECTORS, args.archive / COLOCATED,
                                 "7920", image, *memory_args], cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=1500)
    timeline = log.read_bytes().splitlines()
    if result.returncode:
        raise ValueError(timeline[-1].decode())
    baseline_log = baseline / "model.log"
    motion = out / "au4-raster-direct.log"
    require(digest(baseline_log) == original["verilator_log_sha256"] and functional(timeline) == functional(baseline_log.read_bytes().splitlines()),
            "a stock syntax, start, residual or terminate checkpoint changed")
    require(digest(motion) == original["raster_candidate_log_sha256"], "native Direct motion candidates changed")
    require(digest(image) == original["combined_i420_sha256"] == digest(baseline / RASTER), "joined I420 byte hash differs from stock")
    first, = [int(line.split()[1]) for line in timeline if line.startswith(b"PACKED_FIRST_CYCLES ")]
    credits, = [int(line.split()[1]) for line in timeline if line.startswith(b"PACKED_PEAK_CREDITS ")]
    _, count, total = timeline[-1].split()
    end, = [list(map(int, line.split()[1:])) for line in timeline if line.startswith(b"VCL_END 7919 ")]
    require(int(count) == 7920 and end == [*source["native_positive_terminate"], source["native_cabac_payload_bytes"]],
            "second VCL payload did not terminate and drain at the source checkpoint")
    requests = [int(fields[6]) for line in timeline if (fields := line.split())[0] in MB_TAGS]
    require(len(requests) == 7920 and 1 <= credits <= 4, "packed macroblock or credit coverage differs")
    second = int(total) - first
    scalar = original["cycles_after_first_vcl"]
    return {"gap_cycles": gap, "first_vcl_cycles": first, "second_vcl_cycles": second, "combined_cycles": int(total),
            "scalar_second_vcl_cycles": scalar, "second_vcl_cycle_savings": scalar - second,
            "second_vcl_speedup": scalar / second, "first_vcl_aligned_beats": sum(requests[:3840]),
            "second_vcl_aligned_beats": sum(requests[3840:]), "peak_reference_credits": credits,
            "reference_beat_bytes": 32, "scalar_second_vcl_reads": original["second_vcl_reference_fetches"],
            "native_positive_terminate": end, "combined_i420_sha256": digest(image), "raster_candidate_log_sha256": digest(motion),
            "verilator_log_sha256": digest(log), "replay_resources": (out / "resources.txt").read_text().strip()}


def verified_inputs(args):
    control_path, source_path, donor_path = HERE / CONTROL_NAME, HERE / SOURCE_NAME, HERE.parent / "qpel" / PACKED_PROOF
    for actual, checked in ((args.archive / CONTROL_NAME, control_path), (args.oracle / SOURCE_NAME, source_path),
                            (args.donor / PACKED_PROOF, donor_path)):
        require(digest(actual) == digest(checked), f"sealed replay receipt differs at {actual}")
    control, source, donor = (json.loads(path.read_text()) for path in (control_path, source_path, donor_path))
    for actual, expected in ((args.archive / VECTORS, control["source_vectors_sha256"]),
                             (args.archive / COLOCATED, control["colocated_inputs_sha256"]),
                             (args.oracle / STOCK, source["stock_i420_sha256"]),
                             (args.au0, control["reference_rasters_sha256"]["0"]), (args.au3, control["reference_rasters_sha256"]["3"])):
        require(digest(actual) == expected, f"original native bytes differ at {actual}")
    return control, source, donor


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--gaps", type=int, nargs="+", choices=(0, 3), default=(0, 3))
    args = parser.parse_args()
    control, source, donor = verified_inputs(args)
    control_path, source_path, donor_path = HERE / CONTROL_NAME, HERE / SOURCE_NAME, HERE.parent / "qpel" / PACKED_PROOF
    args.output.mkdir(mode=0o700)
    model, compiled = build(args, control, donor)
    result = {"scope": "Same-instance original Sony AU4 VCL1 and VCL2 with packed reference and scalar residual reconstruction",
              "physical": False, "original_au": 4, "macroblocks": 7920, "combined_i420_bytes": 3041280,
              "scalar_control_sha256": digest(control_path), "stock_source_sha256": digest(source_path),
              "packed_donor_sha256": digest(donor_path), "compiled_sources_sha256": compiled,
              "source_vectors_sha256": control["source_vectors_sha256"], "reference_rasters_sha256": control["reference_rasters_sha256"],
              "build_resources": (args.output / "rtl-build-resources.txt").read_text().strip(), "observations": []}
    for gap in args.gaps:
        observed = replay(args, model, control, source, gap)
        result["observations"].append(observed)
        (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(f"gap {gap}: packed second VCL {observed['second_vcl_cycles']:,} cycles, {observed['second_vcl_aligned_beats']:,} beats", flush=True)


if __name__ == "__main__":
    main()
