#!/usr/bin/env python3
"""Stage a coefficient-token register and synchronous seed ROM on the exact q116 image."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory

from replay_wide_av1_transport import HAWKEYE, replace
import stage_p1_q116_idct
from stage_p1_wide_av1 import canonical, paired_sources, sha, write_profile


PARENT = "5be6f5d467b32194724d604789c928a55daec6e1d53dfdf1e9d3f3b7226ebd94"
COMBINED = "621c67ccfed57c78f8ec9c936545ea3fccb948be17cf22ba3fddd64aa17b93dd"
NARROW_IDCT = "da58770ea3e278ddd294f7efd7635063b2a9bd7ec0ce7424427d3d611b880500"
PACKED_TRANSFORMS = "bfeef5f38c34c5ba727eab4b3a8a356a18f209726496a89308689ef9e3326892"
PIPELINE = "coefficient-token-register-and-small-seed-rom"
RTL = "codec-rtl/p1-stripe"
WRITER = f"{RTL}/av1_dc_camera_tile_writer.sv"
CDF = f"{RTL}/av1_coeff_cdf.sv"
DEFAULTS = f"{RTL}/av1_coeff_cdf_defaults.svh"
WRITER_SHA = "bf116ca48c4873f2cd29d82771f7b578f31f9125957d8c9e5983aeb1417ff358"
ROM_STAGE = Path(__file__).resolve().parents[2] / "entropy/stage_av1_coeff_cdf_rom.py"
TRANSPORT_STAGE = HAWKEYE / "tests/prores-lt-functional/p1-readback/stage_transport_timing.py"


def coefficient_oracle_parent(identity):
    if identity.get("coefficient_pipeline") != PIPELINE:
        return None
    parent = identity["parent"]
    if identity.get("coefficient_oracle_parent") == PARENT:
        if parent in (COMBINED, NARROW_IDCT, PACKED_TRANSFORMS):
            return PARENT
        if identity.get("av1_sequence_header"):
            from stage_q116_level41_high import CONTROL, checked_sequence_header
            from stage_q116_local_fences import local_fence_oracle_matches

            qualifies = parent == CONTROL or local_fence_oracle_matches(identity)
            if "f49_timing_receipts_sha256" in identity:
                from compose_q116_f49_timing import oracle_matches

                qualifies = oracle_matches(identity)
            elif "local_control_receipts_sha256" in identity:
                from compose_q116_local_controls import local_controls_oracle_matches

                qualifies = local_controls_oracle_matches(identity)
            if qualifies and checked_sequence_header(identity):
                return PARENT
    return parent


def retime_coefficients(source):
    source = replace(source, "    state_t state;", """    state_t state;

    typedef struct packed {
        logic size32, chroma;
        logic [2:0] kind;
        logic [4:0] context_id;
        logic [3:0] value, alphabet;
    } coefficient_token_t;
    coefficient_token_t coefficient_token;
    logic coefficient_token_valid;""")
    source = replace(source, "    assign coeff_block_finish_ready = coeff_block_active && !in_valid && coeff_init_ready;\n"
                             "    assign in_ready = coeff_block_active && coeff_input_ready;", """    // Retire both the token register and the CDF before advancing the block.
    assign coeff_block_finish_ready = coeff_block_active && !in_valid &&
        !coefficient_token_valid && coeff_init_ready;
    assign in_ready = coeff_block_active && (!coefficient_token_valid || coeff_input_ready);""")
    source = replace(source, "        .tile_enable_update, .in_valid(in_valid && coeff_block_active), .in_ready(coeff_input_ready),\n"
                             "        .in_size32, .in_chroma, .in_kind, .in_context, .in_value, .in_alphabet,", """        .tile_enable_update, .in_valid(coefficient_token_valid && coeff_block_active), .in_ready(coeff_input_ready),
        .in_size32(coefficient_token.size32), .in_chroma(coefficient_token.chroma),
        .in_kind(coefficient_token.kind), .in_context(coefficient_token.context_id),
        .in_value(coefficient_token.value), .in_alphabet(coefficient_token.alphabet),""")
    return replace(source, "    always_ff @(posedge clk) begin\n        if (rst) state <= IDLE;", """    // The context stencil can refill on the same edge that the CDF consumes
    // the held token. A stalled CDF leaves both the valid bit and data intact.
    always_ff @(posedge clk) begin
        if (rst) coefficient_token_valid <= 1'b0;
        else if (in_ready) coefficient_token_valid <= in_valid;
        if (in_valid && in_ready)
            coefficient_token <= {in_size32, in_chroma, in_kind, in_context, in_value, in_alphabet};
    end

    always_ff @(posedge clk) begin
        if (rst) state <= IDLE;""")


def changes(project, scratch):
    writer = (project / WRITER).read_bytes()
    if sha(writer) != WRITER_SHA:
        raise ValueError("the exact q116 tile writer differs from the timing control")
    cdf, rom = run_path(str(ROM_STAGE))["stage"](project / CDF, project / DEFAULTS, scratch)
    return {WRITER: retime_coefficients(writer.decode()).encode(), CDF: cdf.read_bytes()}, {rom.name: rom.read_bytes()}


def stage(control, output, *, transport=False, inverse_transform=False):
    parent, preparation, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_text())
    original = profile["source_identity"]
    if parent != PARENT or profile["base_id"] != parent or sha(canonical(original)) != parent:
        raise ValueError("expected the source-verified q116 timing control")
    for name, pinned in profile["preparation_sha256"].items():
        if sha((control / name / "preparation.json").read_bytes()) != pinned:
            raise ValueError(f"the exact q116 {name} preparation differs")
    with TemporaryDirectory(prefix="q116-coeff-rom-") as tmp:
        rtl, auxiliary = changes(control / "fit-project", Path(tmp) / "rom")
    if transport:
        rtl.update(run_path(str(TRANSPORT_STAGE))["transport_sources"](control / "fit-project"))
    if inverse_transform:
        rtl.update(stage_p1_q116_idct.sources(control / "fit-project"))
    host_root = control / "linux-module"
    host = {name: (host_root / name).read_bytes() for name in original["linux_source_sha256"]}
    if {name: sha(data) for name, data in host.items()} != original["linux_source_sha256"]:
        raise ValueError("the q116 Linux source differs from the control")
    spec = original["firmware"]
    firmware = (host_root / spec["name"]).read_bytes()
    if len(firmware) != spec["bytes"] or sha(firmware) != spec["sha256"]:
        raise ValueError("the q116 firmware differs from the control")
    scope = "P1 q116 coefficient and transport timing cuts" if transport else "P1 q116 coefficient-token timing cut"
    identity = {**original, "parent": parent, "scope": scope,
                "coefficient_pipeline": PIPELINE,
                "auxiliary_files_sha256": {name: sha(data) for name, data in auxiliary.items()},
                "rtl_changes_sha256": {**original["rtl_changes_sha256"],
                                       **{name: sha(data) for name, data in rtl.items()}}}
    if inverse_transform:
        identity["scope"] += " with interleaved inverse DCT"
        identity["inverse_transform"] = stage_p1_q116_idct.PROFILE
    return write_profile(control, output, preparation, verify, identity, rtl, host, firmware,
                         auxiliary_files=auxiliary)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--transport", action="store_true", help="include checked PCIe upload and Bank A return cuts")
    parser.add_argument("--inverse-transform", action="store_true", help="include the checked interleaved inverse DCT")
    args = parser.parse_args()
    print(stage(args.control.resolve(), args.output.resolve(), transport=args.transport,
                inverse_transform=args.inverse_transform)["base_id"])


if __name__ == "__main__":
    main()
