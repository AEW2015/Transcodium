"""Stage the optional triplet packer and replay the unchanged AU0 scoreboard."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from replay_admission import summarize
from stage_au0_parallel_annexb import TOP, replace_once, sha, sources

BASELINE = HERE.parent / "sony-au0-parallel-annexb-admission.json"
BASELINE_SHA256 = "c0325ebdb9e13717336e5fdae202368ea710e722b934d3d654fe13befbaf0800"
PACKER = HERE / "avc_uhd_tail_triplets.sv"


def overlay(text):
    text = replace_once(text, "MAX_SPOOL_WORDS = MAX_AU_BYTES",
                        "MAX_SPOOL_WORDS = MAX_AU_BYTES / 22'd3 + 22'd8")
    text = replace_once(text, "    logic slice_supported, capture_vcl, store_tail;", """\
    logic slice_supported, capture_vcl, store_tail;
    logic pack_in_ready, pack_out_ready, pack_valid, pack_last, pack_error, pack_idle;
    logic [23:0] pack_bytes;
    logic [1:0] pack_count;""")
    text = replace_once(text, "assign event_ready = state == SCAN && pps_ready;",
                        "assign event_ready = state == SCAN && pps_ready && pack_idle;")
    text = replace_once(text, """\
    assign store_tail = state == SCAN && capture_vcl && !data_error &&
                        words_written < MAX_SPOOL_WORDS;
    assign spool_write_valid = !reset && data_valid && store_tail;
    assign spool_write_addr = words_written;
    assign spool_write_data = {4'd0, data_error, data_last, data_count, data_bytes};
    assign data_ready = state == SCAN && (pps_forwarding ? pps_data_ready :
                                          (!store_tail || spool_write_ready));""", """\
    assign store_tail = state == SCAN && !pack_error && words_written < MAX_SPOOL_WORDS;
    assign spool_write_valid = !reset && pack_valid && store_tail;
    assign spool_write_addr = words_written;
    assign spool_write_data = {4'd0, pack_error, pack_last, pack_count, pack_bytes};
    assign pack_out_ready = state == SCAN && (!store_tail || spool_write_ready);
    assign data_ready = state == SCAN && (pps_forwarding ? pps_data_ready :
                                          (!capture_vcl || pack_in_ready));

    avc_uhd_tail_triplets triplets (
        .clk, .reset(scan_reset),
        .in_valid(state == SCAN && data_valid && capture_vcl), .in_ready(pack_in_ready),
        .in_bytes(data_bytes), .in_count(data_count), .in_last(data_last), .in_error(data_error),
        .out_valid(pack_valid), .out_ready(pack_out_ready), .out_bytes(pack_bytes),
        .out_count(pack_count), .out_last(pack_last), .out_error(pack_error), .idle(pack_idle)
    );""")
    return replace_once(text, """\
                if (data_valid && data_ready && capture_vcl) begin
                    if (data_error || words_written == MAX_SPOOL_WORDS)
                        scan_bad <= 1;
                    if (spool_write_valid) begin
                        words_written <= words_written + 1'b1;
                        tail_end[capture_lane] <= words_written + 1'b1;
                    end
                    if (data_last) begin
                        capture_vcl <= 0;
                        lanes_closed[capture_lane] <= 1;
                    end
                end
                if (input_ended && saw_au_end && headers_idle && !pps_forwarding && pps_ready)
                    state <= FENCE;""", """\
                if (data_valid && data_ready && capture_vcl && (data_last || data_error))
                    capture_vcl <= 0;
                if (pack_valid && pack_out_ready) begin
                    if (!store_tail)
                        scan_bad <= 1;
                    if (spool_write_valid) begin
                        words_written <= words_written + 1'b1;
                        tail_end[capture_lane] <= words_written + 1'b1;
                        if (pack_last)
                            lanes_closed[capture_lane] <= 1;
                    end
                end
                if (input_ended && saw_au_end && headers_idle && !pps_forwarding && pps_ready &&
                    pack_idle && !capture_vcl)
                    state <= FENCE;""")


def stage(args, baseline):
    source = sources(args.serial_stage)
    pins = baseline["admission_source_stage"]["generated_source_sha256"]
    if {name: sha(data) for name, data in source.items()} != pins:
        raise ValueError("base admission sources differ from their exact replay")
    top = f"{TOP}.sv"
    source[top] = overlay(source[top].decode()).encode()
    source[PACKER.name] = PACKER.read_bytes()
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=False)
    for name, data in source.items():
        (work / name).write_bytes(data)
    lint = [args.verilator, "--lint-only", "-Wall", "-Wno-UNUSEDPARAM", "-Wno-UNUSEDSIGNAL",
            "-Wno-PINCONNECTEMPTY", "--top-module", TOP, *(str(work / name) for name in source)]
    with (work / "lint.log").open("w") as log:
        subprocess.run(lint, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=60)
    return work, {name: sha(data) for name, data in source.items()}


def main(args):
    data = BASELINE.read_bytes()
    if sha(data) != BASELINE_SHA256:
        raise ValueError("baseline admission receipt differs")
    baseline = json.loads(data)
    work, sealed = stage(args, baseline)
    receipt = {
        "schema": "hawkeye-sony-au0-coalesced-admission-v1",
        "physical": False,
        "baseline_admission_sha256": BASELINE_SHA256,
        "generated_source_sha256": sealed,
        "lint_passed": True,
        "scope": "standalone admission RTL and modeled external spool",
    }
    (work / "stage.json").write_text(json.dumps(receipt, indent=2) + "\n")
    if args.lint_only:
        return
    if args.annexb is None or args.vectors is None:
        raise ValueError("replay requires the original AU and corresponding private vectors")
    for name, path in (("raw_annexb_sha256", args.annexb), ("original_vectors_sha256", args.vectors)):
        if sha(path.read_bytes()) != baseline[name]:
            raise ValueError(f"original input pin mismatch for {path}")
        receipt[name] = baseline[name]
    driver = HERE.parent / "replay_admission.cpp"
    receipt["driver_sha256"] = sha(driver.read_bytes())
    if receipt["driver_sha256"] != baseline["driver_sha256"]:
        raise ValueError("baseline scoreboard was modified")
    command = ["nice", "-n", "17", args.verilator, "--cc", "--exe", "--build", "-j", "1",
               "--top-module", TOP, "--Mdir", str(work / "obj"),
               *(str(work / name) for name in sealed), str(driver)]
    with (work / "build.log").open("w") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
    output = subprocess.check_output(
        ["nice", "-n", "17", str(work / "obj" / f"V{TOP}"), str(args.annexb), str(args.vectors)],
        text=True, timeout=120,
    )
    (work / "replay.log").write_text(output)
    observed = summarize(output)
    for prior, current in zip(baseline["distribution_cases"], observed["distribution_cases"]):
        if prior["lane_rbsp_bytes"] != current["lane_rbsp_bytes"]:
            raise ValueError("coalescer changed the observed original decoder input bytes")
        if current["spool_words_consumed"] >= prior["spool_words_consumed"]:
            raise ValueError("coalescer did not reduce external word transfers")
    receipt.update(replay_log_sha256=sha(output.encode()), **observed)
    (work / "replay.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial-stage", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--annexb", type=Path)
    parser.add_argument("--vectors", type=Path)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--lint-only", action="store_true")
    main(parser.parse_args())
