"""Run one original Annex B AU0 through the eight-lane I420 picture fence."""

import json
from pathlib import Path
from shutil import disk_usage
import subprocess

from stage_joined_annexb import COMPACT_RESULT, COMPACT_SHA256, TOP, WRITER_RESULT, WRITER_SHA256
from stage_joined_annexb import parser, pinned, sha, stage


def observations(rows, writer):
    def record(tag, names):
        values = [row.split()[1:] for row in rows if row.startswith(f"{tag} ")]
        if len(values) != 1 or len(values[0]) != len(names):
            raise ValueError(f"expected one complete {tag} row")
        return dict(zip(names, map(int, values[0])))

    picture = record("PICTURE", (
        "publication_cycle", "compressed_rbsp_bytes", "macroblocks", "i420_bytes", "completed_aw_w_b",
        "peak_pending_b", "reordered_b", "last_b_cycle", "last_codec_cycle", "peak_live_decoders"))
    ingress = record("ADMISSION", (
        "last_input_byte_cycle", "last_spool_word_write_cycle", "fenced_admission_cycle",
        "last_lane_record_cycle", "distribution_done_cycle", "raw_source_read_lines", "spool_write_lines"))
    memory = record("SHARED", (
        "spool_word_reads", "spool_word_replies", "spool_read_lines", "line_cache_hits",
        "read_write_contests", "read_grants_that_stalled_write", "peak_read_credits"))
    slice_reports = sorted((list(map(int, row.split()[1:])) for row in rows if row.startswith("SLICE ")),
                           key=lambda row: row[0])
    reference = writer["observed"]["slices"]
    if len(slice_reports) != len(reference):
        raise ValueError("missing exact positive terminal")
    slices = []
    for row, expect in zip(slice_reports, reference):
        (lane, first, last, count, bits, rng, offset, start, last_pixel,
         end, rbsp_bytes, input_stalls, writer_stalls) = row
        if (lane, first, last, count, [bits, rng, offset, 1], rbsp_bytes) != (
            expect["lane"], expect["first_mb"], expect["last_mb"], expect["macroblocks"],
            expect["positive_terminal_cabac_state"], expect["rbsp_bytes_consumed"]
        ):
            raise ValueError(f"lane {lane} native terminal differs")
        slices.append(dict(lane=lane, begin_mb=first, end_mb=last, macroblocks=count,
                           terminal_cabac_state=[bits, rng, offset, 1], admission_cycle=start,
                           last_pixel_cycle=last_pixel, decoder_terminal_cycle=end,
                           compressed_rbsp_bytes=rbsp_bytes, input_stall_cycles=input_stalls,
                           writer_stall_cycles=writer_stalls))
    if not (0 < ingress["last_input_byte_cycle"] < ingress["fenced_admission_cycle"] <
            ingress["distribution_done_cycle"] <= picture["last_codec_cycle"] <
            picture["publication_cycle"] and picture["last_b_cycle"] < picture["publication_cycle"]):
        raise ValueError("admission, distribution, decoder and memory fences out of order")
    picture["fenced_admission_to_publication_cycles"] = picture["publication_cycle"] - ingress["fenced_admission_cycle"]
    ingress["dequeue_cycles_through_distribution_done"] = ingress["distribution_done_cycle"] - ingress["fenced_admission_cycle"]
    lane_fields = ("lane", "word_reads", "line_refills", "first_read_cycle", "last_read_cycle",
                   "first_i420_pair_cycle", "last_i420_pair_cycle", "last_i420_b_cycle")
    memory["lanes"] = [dict(zip(lane_fields, map(int, row.split()[1:])))
                       for row in rows if row.startswith("MEMLANE ")]
    if len(memory["lanes"]) != 8 or sum(row["word_reads"] for row in memory["lanes"]) != memory["spool_word_reads"]:
        raise ValueError("missing per-lane read/write measurements")
    return dict(ingress=ingress, shared_memory=memory, picture=picture, slices=slices)


def replay(args):
    work = args.work.resolve()
    mem = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines()
                   if line.startswith("MemAvailable:")))
    disk = disk_usage(work.parent).free
    if mem < 13 * 1024**2 or disk < 8 * 1024**3 + 768 * 1024**2:
        raise ValueError("joined build requires 13 GiB RAM and 8 GiB plus 768 MiB free disk")
    compact = pinned(COMPACT_RESULT, COMPACT_SHA256)
    writer = pinned(WRITER_RESULT, WRITER_SHA256)
    inputs = {
        "raw_annexb_sha256": sha(args.annexb.read_bytes()),
        "original_vectors_sha256": sha(args.vectors.read_bytes()),
        "stock_i420_sha256": sha(args.stock.read_bytes()),
    }
    if (inputs["raw_annexb_sha256"] != compact["raw_annexb_sha256"] or
        inputs["original_vectors_sha256"] != compact["original_vectors_sha256"] or
        inputs["stock_i420_sha256"] != writer["stock_i420_sha256"]):
        raise ValueError("original AU0 fixtures differ from their sealed results")
    staged, tool, env, common, cpp = stage(args)
    obj = work / "obj"
    resources = work / "build.resources"
    with (work / "build.log").open("w") as log:
        subprocess.run(["/usr/bin/time", "-f", "maxrss_kib=%M elapsed_seconds=%e", "-o", resources,
                        "nice", "-n", "17", tool, "--cc", "--exe", "--build", "--output-split", "10000",
                        "--output-split-cfuncs", "1000", "--Mdir", obj, *common, cpp],
                       env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=240)
    print(f"Linked joined original AU0 model ({resources.read_text().strip()})", flush=True)
    binary = obj / f"V{TOP}"
    capture, output = work / "private-ddr-i420.raw", work / "replay.log"
    with output.open("w") as log:
        subprocess.run(["nice", "-n", "17", binary, args.vectors, args.stock, capture,
                        str(int(not args.ready)), args.annexb],
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=900)
    if sha(capture.read_bytes()) != inputs["stock_i420_sha256"]:
        raise ValueError("retired I420 bytes differ from independent stock output")
    receipt = {**staged, **inputs,
               "scope": "single original AU0 through live Annex B, eight native decoders and modeled shared DDR",
               "schema": "hawkeye-sony-au0-joined-annexb-replay-v1",
               "physical": False, "rtl_replay_observed": True, "stalled": not args.ready,
               "memory_policy": "one 32-byte spool cache miss or completed I420 AW/W pair per cycle, round-robin contention",
               "stage_sha256": sha((work / "stage.json").read_bytes()), "model_sha256": sha(binary.read_bytes()),
               "log_sha256": sha(output.read_bytes()), "build_resources": resources.read_text().strip(),
               "observed": observations(output.read_text().splitlines(), writer)}
    (work / "replay.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    options = parser()
    for name in ("annexb", "vectors", "stock"):
        options.add_argument(f"--{name}", type=Path, required=True)
    options.add_argument("--ready", action="store_true")
    replay(options.parse_args())
