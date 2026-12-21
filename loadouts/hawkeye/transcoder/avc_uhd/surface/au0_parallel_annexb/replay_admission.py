"""Replay the original Annex B AU through the source-pinned ingress adapter."""

import argparse
import json
from pathlib import Path
import subprocess

from stage_au0_parallel_annexb import HERE, PINNED_SERIAL_RESULT, TOP, sha, stage


def summarize(output):
    scans, distributions, faults = [], [], []
    lines = output.splitlines()
    if not lines or lines[-1] != "PASS":
        raise ValueError("missing RTL replay PASS")
    for line in lines[:-1]:
        tag, *values = line.split()
        values = list(map(int, values))
        if tag == "SCAN":
            stalled, rejected, source_bytes, words, last_input, fenced = values
            scans.append(dict(stalled=bool(stalled), rejected=bool(rejected), source_bytes=source_bytes,
                              spool_words=words, last_input_cycle=last_input, fenced_admission_cycle=fenced))
        elif tag == "DISTRIBUTION":
            stalled, wall, words, active, *lane_counts = values
            distributions.append(dict(stalled=bool(stalled), distribution_cycles=wall,
                                      spool_words_consumed=words, peak_rd_credits=active,
                                      lane_rbsp_bytes=lane_counts[::2], lane_tail_records=lane_counts[1::2]))
        elif tag == "FAULT":
            faults.append(dict(fault_tokens_forwarded=values[0], pending_returns_drained=values[1]))
        else:
            raise ValueError(f"unexpected replay output {tag!r}")
    if (len(scans), len(distributions), len(faults)) != (4, 2, 1):
        raise ValueError("missing normal, stalled, failed-return or truncated-input case")
    return dict(scan_cases=scans, distribution_cases=distributions, fault_cases=faults)


def replay(args):
    source_receipt = json.loads(PINNED_SERIAL_RESULT.read_text())
    raw_sha, vector_sha = sha(args.annexb.read_bytes()), sha(args.vectors.read_bytes())
    if raw_sha != source_receipt["input_annexb_sha256"] or vector_sha != source_receipt["native_vectors_sha256"]:
        raise ValueError("original Annex B or corresponding native decoder oracle digest differs")
    work = args.work.resolve()
    stage(args.serial_stage, work, args.verilator)
    stage_data = json.loads((work / "stage.json").read_text())
    driver = HERE / "replay_admission.cpp"
    command = [
        "nice", "-n", "17", args.verilator, "--cc", "--exe", "--build", "-j", "1",
        "--top-module", TOP, "--Mdir", str(work / "obj"),
        *(str(work / name) for name in stage_data["generated_source_sha256"]), str(driver),
    ]
    with (work / "build.log").open("w") as log:
        subprocess.run(command, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=120)
    output = subprocess.check_output([
        "nice", "-n", "17", str(work / "obj" / f"V{TOP}"), str(args.annexb), str(args.vectors)
    ], text=True, timeout=120)
    (work / "replay.log").write_text(output)
    receipt = {
        "schema": "hawkeye-sony-au0-parallel-annexb-admission-replay-v1",
        "scope": "standalone RTL ingress and decoder input equivalence with modeled external spool",
        "physical": False,
        "raw_annexb_sha256": raw_sha,
        "original_vectors_sha256": vector_sha,
        "admission_source_stage": stage_data,
        "driver_sha256": sha(driver.read_bytes()),
        "replay_log_sha256": sha(output.encode()),
        **summarize(output),
    }
    (work / "replay.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("serial-stage", "work", "annexb", "vectors"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    replay(parser.parse_args())
