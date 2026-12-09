#!/usr/bin/env python3
"""Separate AV1 packet initialization from the live scaler fence and lease checks."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_p1_wide_av1 import DECKS, HERE, canonical, paired_sources, replace, sha
from stage_p1_wide_av1 import verified_linux_inputs, write_profile
from stage_q116_local_fences import local_fence_oracle_matches


SOURCE = "codec-rtl/p1-stripe/av1_camera_stripe_packet.sv"
SOURCE_SHA256 = "c81463c1ae9c9a9dc534ba21bc0bd98c4fc8774af0fd03e0d8dffc231b5c19a7"
FIT_RECEIPT = HERE / "p1-q116-local-fences-routed-result.json"
MODEL_RECEIPT = HERE / "p1-q116-local-fences-model-result.json"


def register_start(original):
    if sha(original) != SOURCE_SHA256:
        raise ValueError("expected the stripe packet source from the exact e049 fit")
    text = replace(original.decode(), "    logic fill_valid, fill_ready, fill_done_valid;", """    typedef struct packed {
        logic [6:0] order_hint;
        logic disable_frame_end_update_cdf;
        logic context_update_tile_id;
        logic [2:0] loop_filter_sharpness;
        logic loop_filter_delta_enabled;
    } packet_parameters_t;
    packet_parameters_t packet_parameters;
    (* preserve, dont_retime *) logic packet_start_pending;
    logic fill_valid, fill_ready, fill_done_valid;""")
    text = replace(text, "    av1_camera_buffered_packet #(.FRAME_CAPACITY(FRAME_CAPACITY)) packet (\n"
                   "        .clk, .rst, .frame_start_valid(start), .frame_start_ready(packet_start_ready),\n"
                   "        .order_hint, .disable_frame_end_update_cdf, .context_update_tile_id,\n"
                   "        .loop_filter_sharpness, .loop_filter_delta_enabled,", """    // The lease and first source stripe are admitted on the existing edge.
    // Reserve a private packet start and latch its header fields together.
    // Source-buffer fill proceeds while the local start is delivered to the tiles.
    always_ff @(posedge clk) begin
        if (rst)
            packet_start_pending <= 1'b0;
        else if (start)
            packet_start_pending <= 1'b1;
        else if (packet_start_ready)
            packet_start_pending <= 1'b0;

        if (start)
            packet_parameters <= {order_hint, disable_frame_end_update_cdf, context_update_tile_id,
                                  loop_filter_sharpness, loop_filter_delta_enabled};
    end

    av1_camera_buffered_packet #(.FRAME_CAPACITY(FRAME_CAPACITY)) packet (
        .clk, .rst, .frame_start_valid(packet_start_pending), .frame_start_ready(packet_start_ready),
        .order_hint(packet_parameters.order_hint),
        .disable_frame_end_update_cdf(packet_parameters.disable_frame_end_update_cdf),
        .context_update_tile_id(packet_parameters.context_update_tile_id),
        .loop_filter_sharpness(packet_parameters.loop_filter_sharpness),
        .loop_filter_delta_enabled(packet_parameters.loop_filter_delta_enabled),""")
    return text.encode()


def stage(control, output):
    base, preparations, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_bytes())
    routed = json.loads(FIT_RECEIPT.read_bytes())
    model = json.loads(MODEL_RECEIPT.read_bytes())
    identity = profile["source_identity"]
    prep_seals = {deck: sha((control / deck / "preparation.json").read_bytes()) for deck in DECKS}
    codec_miss = routed["critical_setup_paths"][0]
    if (base != profile["base_id"] or base != sha(canonical(identity)) or base != routed["base_id"] or
            base != model["base_id"] or not local_fence_oracle_matches(identity) or
            profile["preparation_sha256"] != prep_seals or model["preparation_sha256"] != prep_seals or
            routed["fit_preparation_sha256"] != prep_seals["fit-project"] or not routed["compile_pass"] or
            codec_miss["clock"] != "clk_125m" or not codec_miss["launch"].endswith("writer|stage_slots[2]") or
            not codec_miss["capture"].endswith("borders[0].store|bottom[58]") or codec_miss["slack_ns"] >= 0):
        raise ValueError("expected the exact e049 paired source and measured writer-to-border violation")
    changed = [register_start((control / deck / SOURCE).read_bytes()) for deck in DECKS]
    if changed[0] != changed[1]:
        raise ValueError("fit and model must use the same registered packet start")
    host, firmware = verified_linux_inputs(control, identity)
    profile_identity = {
        **identity,
        "parent": base,
        "scope": "P1 q116 registered private AV1 packet initialization",
        "packet_start_fit_receipt_sha256": sha(FIT_RECEIPT.read_bytes()),
        "packet_start_parent_model_sha256": sha(MODEL_RECEIPT.read_bytes()),
        "rtl_changes_sha256": {**identity["rtl_changes_sha256"], SOURCE: sha(changed[0])},
    }
    return write_profile(control, output, preparations, verify, profile_identity, {SOURCE: changed[0]}, host, firmware)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(stage(args.control, args.output)["base_id"])
