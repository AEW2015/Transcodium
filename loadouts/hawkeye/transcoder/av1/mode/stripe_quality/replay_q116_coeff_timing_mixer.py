#!/usr/bin/env python3
"""Compare the timing-cut q116 mixer packets and cycle budget with the exact control."""

from argparse import ArgumentParser
from functools import partial
import json
from pathlib import Path
from runpy import run_path
import subprocess

from capture_p1_q118_oracle import decoded_digest
from profile_stripe_tiles import fast_binary_range_writer, profiled_top
from replay_q116_shards import checked_rows
from replay_wide_av1_transport import HAWKEYE, digest
from run_stripe_quality import FRAME_BYTES, build_packet_model
from stage_p1_q116_coeff_timing import CDF, PARENT, WRITER, coefficient_oracle_parent
import stage_p1_q116_idct as idct
from stage_p1_wide_av1 import HERE, canonical, paired_sources, sha
from stage_q116_fdct_timing import PROFILE as FORWARD_PROFILE
from stage_q116_level41_high import PREFIX_SOURCE, checked_sequence_header, retag_control_stream
from stage_q116_local_context import DIAGONALS, EVENTS
from stage_q116_quantizer_pipeline import QUANTIZER
from stage_q116_scan_best_key import SCAN


FDCT_WRAPPER = f"{idct.RTL}/av1_fdct_square.sv"


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("candidate", "scaler_capture", "control_capture", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", required=True)
    parser.add_argument("--frames", type=int, choices=(4, 300), default=4)
    args = parser.parse_args()
    base, preparation, _ = paired_sources(args.candidate)
    profile = json.loads((args.candidate / "profile.json").read_text())
    identity = profile["source_identity"]
    if profile["base_id"] != base or sha(canonical(identity)) != base or coefficient_oracle_parent(identity) != PARENT:
        raise ValueError("expected the exact q116 coefficient timing profile")
    receipt = HERE / "held-out-q116-luma23-300-result.json"
    control = json.loads(receipt.read_text())
    if digest(args.scaler_capture) != control["source_sha256"] or digest(args.control_capture) != control["encoded_sha256"]:
        raise ValueError("expected the exact captured mixer surfaces and complete q116 control stream")
    control_packets = control["packets"][:args.frames]
    if max(control["packets"], key=lambda row: row["stripe_release_cycles"]) not in control_packets:
        raise ValueError("the timing replay must include the worst control picture at its original phase")

    args.output.mkdir(mode=0o700)
    project = args.candidate / "model-project"
    resolver = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["resolve_tool"]
    sources = (WRITER, CDF)
    if context_profile := identity.get("coefficient_context_diagonals"):
        if context_profile != DIAGONALS:
            raise ValueError("unexpected q116 coefficient context layout")
        sources += (EVENTS,)
    lint_rules = ()
    if "inverse_transform" in identity:
        if identity["inverse_transform"] != idct.PROFILE:
            raise ValueError("unexpected q116 inverse transform")
        sources += (idct.LINE, idct.SQUARE)
        if multiplier := identity.get("idct_multiplier_width"):
            if (multiplier["data_bits"], multiplier["weight_bits"]) != (17, 14):
                raise ValueError("unexpected q116 DSP multiplier widths")
            # The proof-gated multiplier discards only the redundant weight sign-extension bit.
            lint_rules = tuple(f'lint_off -rule UNUSEDSIGNAL -file "*/{idct.LINE}" -match "*operand_weight_{port}*"'
                               for port in ("a", "b"))
    if "forward_transform" in identity:
        if identity["forward_transform"] != FORWARD_PROFILE or "inverse_transform" not in identity:
            raise ValueError("unexpected q116 forward transform")
        # The forward and inverse implementations live in the same line and square sources.
        if width := identity.get("fdct_multiplier_width"):
            if (width["data_bits"], width["weight_bits"]) != (18, 15):
                raise ValueError("unexpected q116 forward DSP multiplier widths")
            sources += (FDCT_WRAPPER,)
    elif "fdct_multiplier_width" in identity:
        raise ValueError("a q116 forward multiplier width requires the interleaved forward transform")
    if "quantizer_pipeline" in identity:
        if identity["quantizer_pipeline"] != "registered-product-and-rounding":
            raise ValueError("unexpected q116 quantizer pipeline")
        sources += (QUANTIZER,)
    if "coefficient_scan_best_key" in identity:
        if identity["coefficient_scan_best_key"] != "lane-winner-with-diagonal-key":
            raise ValueError("unexpected q116 coefficient scan ordering")
        sources += (SCAN,)
    level41 = checked_sequence_header(identity)
    if level41:
        sources += (PREFIX_SOURCE,)
    pinned = preparation["model-project"]["direct_files"]
    source_hashes = {name: digest(project / name) for name in sources}
    if any(pinned.get(name) != value or identity["rtl_changes_sha256"].get(name) != value
           for name, value in source_hashes.items()):
        raise ValueError("a q116 mixer override differs from its paired source identity")
    overrides = {Path(name).name: project / name for name in sources}
    range_variant = partial(fast_binary_range_writer, skip_zero_shift=True, merge_regular_normalize=True)
    executable, _, harness = build_packet_model(resolver(args.verilator), args.output,
        control["tile_scratch_capacity_bytes"], control["packet_capacity_bytes"], 116,
        testbench=partial(profiled_top, record_tile_length=True), range_variant=range_variant,
        luma_frequencies=23, left_luma_frequencies=23, source_overrides=overrides, lint_rules=lint_rules)
    capture = args.output / "camera.av1.obu"
    with (args.output / "packets.log").open("wb") as trace:
        subprocess.run([executable, args.scaler_capture, capture, str(args.frames), "38", "4"],
                       cwd=project, stdout=trace, stderr=subprocess.STDOUT, check=True)
    rows, tiles = checked_rows(args.output, args.frames, control)
    exact_size = sum(row["bytes"] for row in control_packets)
    with args.control_capture.open("rb") as stream:
        expected = stream.read(exact_size)
    if level41:
        expected = retag_control_stream(expected, [row["bytes"] for row in control_packets])
    if expected != capture.read_bytes():
        raise ValueError("a candidate mixer AV1 picture differs from the exact q116 oracle")
    decoders = {name: decoded_digest(args.ffmpeg, name, capture, FRAME_BYTES * args.frames)
                for name in ("libdav1d", "libaom-av1")}
    if len(set(decoders.values())) != 1:
        raise ValueError("the two stock decoders disagree on the candidate mixer replay")
    if args.frames == 300 and decoders != control["stock_decoded_i420_sha256"]:
        raise ValueError("the complete timing candidate decode differs from the full mixer control")
    measured = [{"picture": old["frame"], "bytes": row[1], "control_cycles": old["stripe_release_cycles"],
                 "candidate_cycles": row[3], "delta_cycles": row[3] - old["stripe_release_cycles"]}
                for old, row in zip(control_packets, rows, strict=True)]
    worst = max(row[3] for row in rows)
    result = {"scope": "q116 exact mixer packet timing comparison at original input phase", "physical_hardware": False,
              "candidate_base_id": base, "reference_receipt_sha256": digest(receipt), "frames": args.frames,
              "harness_sha256": digest(harness), "source_overrides_sha256": source_hashes,
              "capture_sha256": digest(capture), "stock_i420_sha256": decoders,
              "maximum_release_cycles": worst, "cycles_inside_32_hz": 3_906_250 - worst,
              "modeled_worst_fps": 125_000_000 / worst, "peak_tile_bytes": max(t[2] for pair in tiles for t in pair),
              "packets": measured}
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    if worst > 3_906_250:
        raise ValueError("the timing candidate exceeds the 32 Hz mixer budget")


if __name__ == "__main__":
    main()
