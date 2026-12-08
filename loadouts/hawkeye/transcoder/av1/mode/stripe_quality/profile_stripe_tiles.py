#!/usr/bin/env python3
"""Measure tile producer occupancy on the pinned q104 held-out picture."""

import argparse
from fractions import Fraction
from functools import partial
import json
from pathlib import Path
import shutil
import subprocess

from run_stripe_quality import (FRAME_BYTES, LARGE_PACKET_CAPACITY, PROBE_TILE_CAPACITIES, build_packet_model,
                                checked_change, decode_exact, diagnostic_top, digest, file_prefix_digest, score)


SCALER_FRAME_SHA = "3bd4c8f6e6964a0e7888e4dcc542d81dacff1175c2ab3f9a1da4e5a8e8fb9c74"
Q104_PACKET_SHA = "545009133488a7002b1584765a4709b20b1da52fa12e1dcdbd1ad8871b8233b7"
QINDEX = 104
STATE_NAMES = ("accept", "scale", "interval", "normalize", "shift", "bypass_update", "spill", "patch_read", "patch_write")
COUNTERS = {
    "pixel_requested_but_not_ready": "{source}.req_valid && !{source}.req_ready",
    "plane_requested_pixel_without_valid": "|({core}.pixel_ready & ~{core}.pixel_valid)",
    "plane_accepted_pixel": "|({core}.pixel_ready & {core}.pixel_valid)",
    "coeff_valid_cdf_not_ready": "{cdf}.in_valid && !{cdf}.in_ready",
    "coeff_out_waiting_for_range": "{cdf}.out_valid && !{cdf}.out_ready",
    "range_ready_without_token": "{coder}.in_ready && !{coder}.in_valid",
    "range_busy_with_token_waiting": "!{coder}.in_ready && {coder}.in_valid",
    "range_busy_without_token_waiting": "!{coder}.in_ready && !{coder}.in_valid",
    "range_accepted_token": "{coder}.in_valid && {coder}.in_ready && !{coder}.finish",
    "range_accepted_binary_token": "{coder}.in_valid && {coder}.in_ready && !{coder}.finish && binary_token",
}


def profiled_top(original, work):
    target = diagnostic_top(original, work)
    path = "dut.packet.frame_encoder.tiles[tile]"
    core = f"{path}.engine.tile"
    coder = f"{core}.writer.writer"
    aliases = {"core": core, "source": f"{path}.source", "coder": coder, "cdf": f"{core}.writer.coefficients"}
    clocks = "\n".join(f"                if ({condition.format(**aliases)}) value[{i}] <= value[{i}] + 1;"
                       for i, condition in enumerate(COUNTERS.values()))
    values = ", ".join(["tile", "elapsed", *(f"value[{i}]" for i in range(len(COUNTERS))),
                        *(f"state_count[{i}]" for i in range(len(STATE_NAMES)))])
    columns = " ".join(["%0d"] * (2 + len(COUNTERS) + len(STATE_NAMES)))
    monitor = f"""    for (genvar tile = 0; tile < 2; tile++) begin : profile_tile
        logic measuring;
        logic binary_token;
        int unsigned elapsed, value[{len(COUNTERS)}], state_count[{len(STATE_NAMES)}];
        assign binary_token = {coder}.alphabet_size == 2 &&
            (({coder}.symbol_index == 0 && {coder}.icdf_before == 32768 && {coder}.icdf_after == 16384) ||
             ({coder}.symbol_index == 1 && {coder}.icdf_before == 16384 && {coder}.icdf_after == 0));
        always_ff @(posedge clk) begin
            if (rst || (frame_start_valid && frame_start_ready)) begin
                measuring <= !rst;
                elapsed <= 0;
                value <= '{{default: '0}};
                state_count <= '{{default: '0}};
            end else if (measuring && {coder}.out_valid) begin
                measuring <= 0;
                $display("AV1_TILE_PROFILE {columns}", {values});
            end else if (measuring) begin
                elapsed <= elapsed + 1;
                if (int'({coder}.state) >= {len(STATE_NAMES)}) $fatal(1, "unexpected range writer state before tile drain");
                state_count[int'({coder}.state)] <= state_count[int'({coder}.state)] + 1;
{clocks}
            end
        end
    end
"""
    text = checked_change(target.read_text(), "endmodule\n", monitor + "endmodule\n")
    target.write_text(text)
    return target


def fast_binary_range_writer(source, work, *, skip_zero_shift=False):
    text = source.read_text()
    text = checked_change(text, "    logic equiprobable;", "    logic binary_token;")
    text = checked_change(text, "    assign split_half =", """    assign binary_token = alphabet_size == 2 &&
        ((symbol_index == 0 && icdf_before == 32768 && icdf_after == 16384) ||
         (symbol_index == 1 && icdf_before == 16384 && icdf_after == 0));
    assign split_half =""")
    text = checked_change(text, """            end else begin
                equiprobable <= alphabet_size == 2 &&
                    ((symbol_index == 0 && icdf_before == 32768 && icdf_after == 16384) ||
                     (symbol_index == 1 && icdf_before == 16384 && icdf_after == 0));
                upper_endpoint <= icdf_before;""", """            end else if (binary_token) begin
                // Use the committed range from the previous symbol. A take
                // from SPILL already implies that no byte remains to write.
                interval <= symbol_index == 0 ? complementary_half : split_half;
                low_increment <= symbol_index == 0 ? 17'd0 : complementary_half;
                state <= BYPASS_UPDATE;
            end else begin
                upper_endpoint <= icdf_before;""")
    text = checked_change(text, """            SCALE: if (equiprobable) begin
                // Symbol zero uses the uppermost interval, with zero offset.
                interval <= upper_endpoint[15] ? complementary_half : split_half;
                low_increment <= upper_endpoint[15] ? 17'd0 : complementary_half;
                state <= BYPASS_UPDATE;
            end else begin""", "            SCALE: begin")
    if skip_zero_shift:
        text = checked_change(text, """            NORMALIZE: begin
                unshifted_low <= low + 40'(low_increment);""", """            NORMALIZE: if (interval[15]) begin
                // This interval is already normalized. SHIFT would add zero
                // to count and copy the same low/range values into SPILL.
                low <= low + 40'(low_increment);
                rng <= interval[15:0];
                state <= SPILL;
            end else begin
                unshifted_low <= low + 40'(low_increment);""")
    target = work / source.name
    target.write_text(text)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nv12", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", type=lambda value: Path(value).absolute(), required=True)
    parser.add_argument("--fast-binary", action="store_true", help="stage the equivalence candidate for binary intervals")
    parser.add_argument("--skip-zero-shift", action="store_true", help="also bypass the zero-shift regular normalization cycle")
    args = parser.parse_args()
    if args.skip_zero_shift and not args.fast_binary:
        parser.error("--skip-zero-shift requires --fast-binary")
    args.frames = 1
    args.fps = Fraction(30000, 1001)
    if file_prefix_digest(args.nv12, FRAME_BYTES) != SCALER_FRAME_SHA:
        raise ValueError("expected the exact first held-out q104 surface")
    work = args.output
    work.mkdir(mode=0o700)
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    candidate = partial(fast_binary_range_writer, skip_zero_shift=args.skip_zero_shift) if args.fast_binary else None
    model, receipt, harness = build_packet_model(tool, work, PROBE_TILE_CAPACITIES[-1], LARGE_PACKET_CAPACITY, QINDEX,
                                                 testbench=profiled_top, range_variant=candidate)
    encoded = work / "camera.av1.obu"
    log = work / "packets.log"
    with log.open("wb") as output:
        subprocess.run([model, args.nv12, encoded, "1", "38", "4"], stdout=output, stderr=subprocess.STDOUT, check=True)
    if digest(encoded) != Q104_PACKET_SHA:
        raise ValueError("the profiled q104 output differs from the exact previously decoded packet")
    counts, = [line for line in log.read_text().splitlines() if line and line.split()[0].isdigit()]
    row = [int(value) for value in counts.split()]
    summaries = {}
    for line in log.read_text().splitlines():
        if line.startswith("AV1_TILE_PROFILE "):
            tile, elapsed, *values = map(int, line.split()[1:])
            name = ("left", "right")[tile]
            measures = dict(zip(COUNTERS, values[:len(COUNTERS)], strict=True))
            states = dict(zip(STATE_NAMES, values[len(COUNTERS):], strict=True))
            if name in summaries or sum(states.values()) != elapsed:
                raise ValueError("tile interval record was duplicated or incomplete")
            summaries[name] = {"cycles_to_buffered_tile_ready": elapsed, "counters": measures, "range_states": states}
    if len(summaries) != 2 or row[0] != 0 or row[1] != encoded.stat().st_size:
        raise ValueError("missing a tile profile or exact packet retirement")
    pixels, decoders = decode_exact(args, encoded, work)
    metrics = score(args, args.nv12, pixels, work)
    result = {"scope": "First held-out 1080p q104 stripe frame with exact range-writer occupancy",
              "physical_hardware": False, "qindex": QINDEX, "fast_binary": args.fast_binary, "skip_zero_shift": args.skip_zero_shift,
              "scaler_frame_sha256": SCALER_FRAME_SHA, "encoded_sha256": Q104_PACKET_SHA,
              "stripe_receipt_sha256": digest(receipt), "capture_driver_sha256": digest(harness),
              "testbench_sha256": digest(work / "av1_camera_bank_a_packet_tb.sv"),
              "staged_range_writer_sha256": digest(work / "av1_tile_range_writer.sv") if candidate else None,
              "packet_capacity_bytes": LARGE_PACKET_CAPACITY, "tile_scratch_capacity_bytes": PROBE_TILE_CAPACITIES[-1],
              "maximum_packet_bytes": row[1], "stripe_release_cycles": row[3], "modeled_fps_at_125_mhz": 125e6 / row[3],
              "decoder_i420_sha256": decoders, "vmaf": metrics, "tiles": summaries}
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
