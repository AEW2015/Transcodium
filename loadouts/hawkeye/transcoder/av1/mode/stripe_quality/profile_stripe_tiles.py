#!/usr/bin/env python3
"""Measure tile producer occupancy on the pinned held-out picture."""

import argparse
from fractions import Fraction
from functools import partial
import json
from pathlib import Path
import re
import shutil
import subprocess

from run_stripe_quality import (FRAME_BYTES, LARGE_PACKET_CAPACITY, PROBE_TILE_CAPACITIES, build_packet_model,
                                checked_change, decode_exact, diagnostic_top, digest, fault_evidence,
                                file_prefix_digest, score)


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


def profiled_top(original, work, *, record_tile_length=False):
    target = diagnostic_top(original, work)
    path = "dut.packet.frame_encoder.tiles[tile]"
    core = f"{path}.engine.tile"
    coder = f"{core}.writer.writer"
    aliases = {"core": core, "source": f"{path}.source", "coder": coder, "cdf": f"{core}.writer.coefficients"}
    clocks = "\n".join(f"                if ({condition.format(**aliases)}) value[{i}] <= value[{i}] + 1;"
                       for i, condition in enumerate(COUNTERS.values()))
    prefix = ["tile", "elapsed", f"{coder}.tile_length"] if record_tile_length else ["tile", "elapsed"]
    values = ", ".join([*prefix, *(f"value[{i}]" for i in range(len(COUNTERS))),
                        *(f"state_count[{i}]" for i in range(len(STATE_NAMES)))])
    columns = " ".join(["%0d"] * (len(prefix) + len(COUNTERS) + len(STATE_NAMES)))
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


def merge_regular_interval_normalize(text):
    text = checked_change(text, "    logic binary_token;\n", """    logic binary_token;
    logic [39:0] low_plus_range, interval_low;
    logic [16:0] next_interval;
""")
    text = checked_change(text, "    always_comb begin\n        byte_shift", """    assign next_interval = upper_scaled - lower_scaled;
    assign interval_low = low_plus_range - 40'(upper_scaled);

    always_comb begin
        byte_shift""")
    text = checked_change(text, "                state <= INTERVAL;\n", """                // Reorder the additions modulo 2^40 so the next stage needs
                // one subtraction for low and a parallel subtraction for range.
                low_plus_range <= low + 40'(rng);
                state <= INTERVAL;
""")
    return checked_change(text, """            INTERVAL: begin
                interval <= upper_scaled - lower_scaled;
                low_increment <= 17'(rng) - upper_scaled;
                state <= upper_scaled > 17'(rng) || lower_scaled >= upper_scaled ? FAILED : NORMALIZE;
            end
            NORMALIZE: if (interval[15]) begin
                // This interval is already normalized. SHIFT would add zero
                // to count and copy the same low/range values into SPILL.
                low <= low + 40'(low_increment);
                rng <= interval[15:0];
                state <= SPILL;
            end else begin
                unshifted_low <= low + 40'(low_increment);
                shift_amt <= leading_zeros(interval[15:0]);
                state <= SHIFT;
            end
""", """            INTERVAL: begin
                if (upper_scaled > 17'(rng) || lower_scaled >= upper_scaled) begin
                    state <= FAILED;
                end else if (next_interval[15]) begin
                    low <= interval_low;
                    rng <= next_interval[15:0];
                    state <= SPILL;
                end else begin
                    interval <= next_interval;
                    unshifted_low <= interval_low;
                    shift_amt <= leading_zeros(next_interval[15:0]);
                    state <= SHIFT;
                end
            end
""")


def fast_binary_range_writer(source, work, *, skip_zero_shift=False, merge_regular_normalize=False):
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
    if merge_regular_normalize:
        text = merge_regular_interval_normalize(text)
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
    parser.add_argument("--merge-regular-normalize", action="store_true", help="fold regular normalization into interval calculation")
    parser.add_argument("--probe-qindex", type=int, default=QINDEX, help="fixed qindex for the diagnostic RTL model")
    parser.add_argument("--luma-frequencies", type=int, default=20, help="retain a square of this width in each luma transform")
    parser.add_argument("--left-luma-frequencies", type=int, help="override the left tile's luma window")
    args = parser.parse_args()
    if args.merge_regular_normalize:
        args.fast_binary = args.skip_zero_shift = True
    if args.skip_zero_shift and not args.fast_binary:
        parser.error("--skip-zero-shift requires --fast-binary")
    if not 1 <= args.probe_qindex <= 255:
        parser.error("the diagnostic qindex must be between 1 and 255")
    if not 1 <= args.luma_frequencies <= 32:
        parser.error("the luma frequency window must be between 1 and 32")
    left_luma = args.luma_frequencies if args.left_luma_frequencies is None else args.left_luma_frequencies
    if not 1 <= left_luma <= 32:
        parser.error("the left tile's luma frequency window must be between 1 and 32")
    args.frames = 1
    args.fps = Fraction(30000, 1001)
    if file_prefix_digest(args.nv12, FRAME_BYTES) != SCALER_FRAME_SHA:
        raise ValueError("expected the exact first held-out q104 surface")
    work = args.output
    work.mkdir(mode=0o700)
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    candidate = partial(fast_binary_range_writer, skip_zero_shift=args.skip_zero_shift,
                        merge_regular_normalize=args.merge_regular_normalize) if args.fast_binary else None
    record_tile_length = args.probe_qindex != QINDEX or args.luma_frequencies != 20 or left_luma != 20
    bench = partial(profiled_top, record_tile_length=record_tile_length)
    tile_capacity = PROBE_TILE_CAPACITIES[-1]
    model, receipt, harness = build_packet_model(tool, work, tile_capacity, LARGE_PACKET_CAPACITY, args.probe_qindex,
                                                 testbench=bench, range_variant=candidate, luma_frequencies=args.luma_frequencies,
                                                 left_luma_frequencies=left_luma)
    encoded = work / "camera.av1.obu"
    log = work / "packets.log"
    with log.open("wb") as output:
        captured = subprocess.run([model, args.nv12, encoded, "1", "38", "4"], stdout=output, stderr=subprocess.STDOUT)
    result = {"scope": "First held-out 1080p stripe frame with exact range-writer occupancy",
              "physical_hardware": False, "qindex": args.probe_qindex, "fast_binary": args.fast_binary,
              "skip_zero_shift": args.skip_zero_shift, "source_sha256": digest(args.nv12),
              "luma_frequency_window": args.luma_frequencies, "chroma_frequency_window": 10,
              "left_luma_frequency_window": left_luma,
              "scaler_frame_sha256": SCALER_FRAME_SHA, "fps": str(args.fps), "gop": 1,
              "stripe_receipt_sha256": digest(receipt), "capture_driver_sha256": digest(harness),
              "testbench_sha256": digest(work / "av1_camera_bank_a_packet_tb.sv"),
              "staged_range_writer_sha256": digest(work / "av1_tile_range_writer.sv") if candidate else None,
              "staged_source_sha256": {path.name: digest(path) for path in work.glob("*.sv")},
              "packet_capacity_bytes": LARGE_PACKET_CAPACITY, "tile_scratch_capacity_bytes": tile_capacity}
    if args.merge_regular_normalize:
        result["merge_regular_normalize"] = True
    if captured.returncode:
        if "AV1_RTL_FAULT " in log.read_text():
            result["fault"] = fault_evidence(log, args.nv12, encoded.stat().st_size, tile_capacity,
                                             args.probe_qindex, LARGE_PACKET_CAPACITY)
            (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        captured.check_returncode()
    packet_sha = digest(encoded)
    if not record_tile_length and packet_sha != Q104_PACKET_SHA:
        raise ValueError("the profiled q104 output differs from the exact previously decoded packet")
    lines = log.read_text().splitlines()
    counts, = [line for line in lines if re.fullmatch(r"\d+(?: \d+)*", line)]
    row = [int(value) for value in counts.split()]
    summaries = {}
    for line in lines:
        if line.startswith("AV1_TILE_PROFILE "):
            tile, elapsed, *values = map(int, line.split()[1:])
            name = ("left", "right")[tile]
            tile_bytes = {}
            if record_tile_length:
                tile_bytes["completed_tile_bytes"], *values = values
                if not 0 < tile_bytes["completed_tile_bytes"] <= tile_capacity:
                    raise ValueError("the tile finished outside its declared scratch capacity")
            measures = dict(zip(COUNTERS, values[:len(COUNTERS)], strict=True))
            states = dict(zip(STATE_NAMES, values[len(COUNTERS):], strict=True))
            if name in summaries or sum(states.values()) != elapsed:
                raise ValueError("tile interval record was duplicated or incomplete")
            summaries[name] = {"cycles_to_buffered_tile_ready": elapsed, **tile_bytes, "counters": measures, "range_states": states}
    if len(summaries) != 2 or row[0] != 0 or row[1] != encoded.stat().st_size:
        raise ValueError("missing a tile profile or exact packet retirement")
    pixels, decoders = decode_exact(args, encoded, work)
    metrics = score(args, args.nv12, pixels, work)
    result.update(encoded_sha256=packet_sha, maximum_packet_bytes=row[1], stripe_release_cycles=row[3],
                  modeled_fps_at_125_mhz=125e6 / row[3], equivalent_bits_per_second=float(row[1] * 8 * args.fps),
                  decoder_i420_sha256=decoders, vmaf=metrics, tiles=summaries)
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
