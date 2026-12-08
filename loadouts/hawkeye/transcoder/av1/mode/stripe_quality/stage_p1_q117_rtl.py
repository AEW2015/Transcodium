#!/usr/bin/env python3
"""Stage a measured AV1 quantizer as a source overlay for the c011 P1 deck."""

from argparse import ArgumentParser
import json
from pathlib import Path

from p1_q118_sixty import TRANSPORT_BASE, WRITER_SHA
from replay_wide_av1_transport import replace
from run_stripe_quality import QUANTIZER_SITES
from stage_p1_wide_av1 import HERE, canonical, paired_sources, sha


WRITER = "codec-rtl/av1_tile_range_writer.sv"
STRIPE = "codec-rtl/p1-stripe"


def measured_probe_sha(qindex):
    if qindex == 117:
        selected = json.loads((HERE / "qindex-mixer-window-result.json").read_text())["selected_for_full_replay"]
        return selected["first_picture_receipt_sha256"]
    if qindex == 116:
        receipt = json.loads((HERE / "q116-hard-window-result.json").read_text())
        if receipt["qindex"] != 116 or receipt["luma_frequency_window"] != 23 or receipt["chroma_frequency_window"] != 10:
            raise ValueError("the checked short q116 profile differs")
        return receipt["q116_probe_receipt_sha256"]
    raise ValueError("expected a measured q116 or q117 profile")


def stage(control, probe, output, qindex=117):
    parent, preparation, _ = paired_sources(control)
    profile = json.loads((control / "profile.json").read_text())
    identity = profile["source_identity"]
    if parent != TRANSPORT_BASE or profile["base_id"] != parent or sha(canonical(identity)) != parent:
        raise ValueError("expected the verified c011 coordinate and transport decks")
    for name, expected in profile["preparation_sha256"].items():
        if sha((control / name / "preparation.json").read_bytes()) != expected:
            raise ValueError(f"the c011 {name} preparation differs")
    probe_bytes = probe.read_bytes()
    if sha(probe_bytes) != measured_probe_sha(qindex):
        raise ValueError(f"the q{qindex} RTL probe differs from the checked measured candidate")
    evidence = json.loads(probe_bytes)
    codec_profile = {"qindex": qindex, "luma_frequency_window": 23, "chroma_frequency_window": 10,
                     "range_writer_sha256": WRITER_SHA}
    if (not evidence.get("merge_regular_normalize")
            or any(evidence[key] != codec_profile[key] for key in ("qindex", "luma_frequency_window", "chroma_frequency_window"))
            or evidence["staged_range_writer_sha256"] != WRITER_SHA
            or preparation["fit-project"]["direct_files"][WRITER] != WRITER_SHA):
        raise ValueError(f"the probe and c011 range writer must match the measured q{qindex} profile")

    rtl, source_hashes = {}, {}
    project = control / "fit-project"
    for module, count in QUANTIZER_SITES.items():
        name = f"{STRIPE}/{module}"
        source = (project / name).read_bytes()
        source_hashes[name] = sha(source)
        text = replace(source.decode(), "8'd118", f"8'd{qindex}", count=count)
        if module == "av1_camera_overlap_plane.sv":
            text = replace(text, "CHROMA ? 6'd10 : 6'd22", "CHROMA ? 6'd10 : 6'd23")
        rtl[name] = text.encode()
        # The integrated frame file also carries the wide-slot and direct-coordinate ports.
        if module != "av1_camera_buffered_frame.sv" and sha(rtl[name]) != evidence["staged_source_sha256"][module]:
            raise ValueError(f"the integrated q{qindex} quantizer source differs at {name}")

    updated = {name: sha(value) for name, value in rtl.items()}
    source_overlay = {"parent_base_id": parent, "codec_profile": codec_profile,
                      "updated_rtl_sha256": updated, "probe_receipt_sha256": sha(probe_bytes)}
    mapping = {"scope": f"Measured q{qindex} codec parameter sources prepared for the c011 P1 codec and transport",
               "physical_hardware": False, "routed_timing": False, "full_board_model": False,
               "source_overlay_sha256": sha(canonical(source_overlay)), "source_overlay": source_overlay,
               "parent_preparation_sha256": profile["preparation_sha256"], "parent_rtl_sha256": source_hashes,
               "camera_oracle_binding": f"requires the original camera capture from the selected q{qindex} model",
               "linux_firmware_binding": f"requires firmware and a matched host profile built for that q{qindex} camera capture"}
    output.mkdir()
    for name, data in rtl.items():
        target = output / "rtl" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (output / "source-mapping.json").write_text(json.dumps(mapping, indent=2) + "\n")
    return mapping


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("c011_profile", "selected_probe", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--qindex", type=int, choices=(116, 117), default=117)
    args = parser.parse_args()
    print(stage(args.c011_profile, args.selected_probe, args.output, args.qindex)["source_overlay_sha256"])


if __name__ == "__main__":
    main()
