#!/usr/bin/env python3
"""Stage a source-pinned 128 KiB HawkEye P1 q120 image and its matched Linux module."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
from struct import Struct
from tempfile import TemporaryDirectory

from replay_wide_av1_transport import CAPACITY, HAWKEYE, P1_BASE, replace, wide_c2h, wide_writer


HERE = Path(__file__).resolve().parent
P1 = HERE.parent / "p1_stripe"
PROFILE_DIR = HAWKEYE / "transcoder/bench/native_dma/profiles"
HOST_PROFILE = "prores-hd-module"
PROFILE_SHA256 = "f8381f02e67b3302ad923ce10ca3437eb1bf1bd59d5afcb516f94b515c274938"
FIRMWARE = "prores-lt-av1-wide-6.hwp"
PROGRESSIVE_PARENT = "38815f426a6a7b158679dc38522d01eed485cfab43b19253354d8d5403332557"
WIDE_CAPS = (CAPACITY // 1024 << 16) | 1
PROGRESSIVE_WIDE_CAPS = (CAPACITY // 1024 << 16) | 2
FRAME_PAYLOAD_CAPACITY = CAPACITY - 15
TILE_CAPACITY = 65534
PROJECT = "hawkeye_prores_av1_fit"
TOP = f"{PROJECT}.sv"
QSF = f"{PROJECT}.qsf"
DECKS = ("fit-project", "model-project")
FORMAT = Struct("<8s6I6I")


def sha(data):
    return sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def original_packets(packets):
    receipt = json.loads((P1 / "p1-stripe-native-replay.json").read_text())
    source = [packets.joinpath(f"frame-{i}.prores").read_bytes() for i in range(6)]
    if [sha(packet) for packet in source] != receipt["submitted_packet_sha256"]:
        raise ValueError("the fixture must contain the exact six original ProRes packets")
    return source


def package_firmware(source, output):
    header = FORMAT.pack(b"HWPFX001", *(len(packet) for packet in source), *(len(packet) for packet in output))
    return header + b"".join(data for pair in zip(source, output, strict=True) for data in pair)


def firmware_bundle(packets, oracle):
    receipt = json.loads((P1 / "p1-stripe-native-replay.json").read_text())
    stripe = json.loads((HERE.parent / "stripe_packet/camera-stripe-packet-result.json").read_text())
    source = original_packets(packets)
    video = oracle.read_bytes()
    if sha(video) != receipt["capture_sha256"]:
        raise ValueError("the fixture must contain the exact six original ProRes packets and q120 oracle")
    offset = 0
    output = []
    for frame in stripe["frames"]:
        end = offset + frame["packet_bytes"]
        output.append(video[offset:end])
        if len(output[-1]) > CAPACITY or sha(output[-1]) != frame["packet_sha256"]:
            raise ValueError("q120 packet extent or digest differs from the stripe oracle")
        offset = end
    if offset != len(video) or len(output) != 6:
        raise ValueError("expected six complete q120 output packets")
    return package_firmware(source, output)


def linux_sources(firmware, wide_caps, firmware_name=FIRMWARE):
    profiles = json.loads((PROFILE_DIR / "profiles.json").read_text())
    profile = profiles[HOST_PROFILE]
    if sha(canonical(profile)) != PROFILE_SHA256:
        raise ValueError("the released kernel profile differs from the pinned source declaration")
    read = run_path(str(PROFILE_DIR / "prepare.py"))["checked_bytes"]
    sources = {name: read(PROFILE_DIR / entry["path"], entry["sha256"]) for name, entry in profile["sources"].items()}
    abi = sources["hawkeye_payload_abi.h"].decode()
    abi = replace(abi, "#define HAWKEYE_PAYLOAD_MAX_C2H 65536U",
                  f"#define HAWKEYE_PAYLOAD_MAX_C2H {CAPACITY}U\n#define HAWKEYE_PAYLOAD_C2H_WIDE_CAPS 0x{wide_caps:08x}U")
    sources["hawkeye_payload_abi.h"] = abi.encode()
    paced = sources["hawkeye_paced_two_slot.h"].decode()
    paced = replace(paced, "#define HK_MAX_OUTPUT 0x00010000U", f"#define HK_MAX_OUTPUT 0x{CAPACITY:08x}U")
    sources["hawkeye_paced_two_slot.h"] = paced.encode()
    scheduler = sources["hawkeye_paced_two_slot.c"].decode()
    scheduler = replace(scheduler, "frame->keyframe != (index % 3 == 0)", "!frame->keyframe")
    sources["hawkeye_paced_two_slot.c"] = scheduler.encode()
    native = sources["hawkeye_native_diag.c"].decode()
    native = replace(native, "#define PACED_FIRMWARE_BYTES 5848950U", f"#define PACED_FIRMWARE_BYTES {len(firmware)}U")
    expected = re.search(r"expected_sha256\[SHA256_DIGEST_SIZE\] = \{ [^\n]+ \};", native)
    if not expected:
        raise ValueError("expected the pinned firmware SHA-256 declaration")
    literal = ", ".join(f"0x{value:02x}" for value in sha256(firmware).digest())
    native = replace(native, expected[0], f"expected_sha256[SHA256_DIGEST_SIZE] = {{ {literal} }};")
    native = replace(native, "output_bytes > 0x00010000U", "output_bytes > HAWKEYE_PAYLOAD_MAX_C2H")
    native = replace(native, '"hawkeye/prores-av1-6.hwp"', f'"hawkeye/{firmware_name}"')
    native = replace(native, "(paced_seconds != 3 && paced_seconds != 600)", "paced_seconds != 3")
    sources["hawkeye_native_diag.c"] = native.encode()
    linux = sources["hawkeye_paced_two_slot_linux.h"].decode()
    linux = replace(linux, "readl(bar + HAWKEYE_PAYLOAD_C2H_CAPS) != 1",
                    "readl(bar + HAWKEYE_PAYLOAD_C2H_CAPS) != HAWKEYE_PAYLOAD_C2H_WIDE_CAPS")
    linux = replace(linux, ".keyframe = index % 3 == 0,", ".keyframe = true,")
    sources["hawkeye_paced_two_slot_linux.h"] = linux.encode()
    return sources


def rtl_sources(project, wide_caps):
    sources = {}

    def update(path, *pairs):
        data = (project / path).read_text()
        for before, after in pairs:
            data = replace(data, before, after)
        sources[path] = data.encode()

    writer = "codec-rtl/prores_av1_egress_writer.sv"
    c2h = "prepared/native_dma/hawkeye_dma_c2h.sv"
    sources[writer] = wide_writer((project / writer).read_text()).encode()
    sources[c2h] = wide_c2h((project / c2h).read_text()).encode()
    update("codec-rtl/prores_memory_av1_shared.sv", (".FRAME_CAPACITY(65521)", f".FRAME_CAPACITY({FRAME_PAYLOAD_CAPACITY})"))
    update("codec-rtl/p1-stripe/av1_camera_buffered_frame.sv",
           ("    av1_two_tile_obu #(.FRAME_CAPACITY(FRAME_CAPACITY)) assemble (",
            f"    av1_two_tile_obu #(.FRAME_CAPACITY(FRAME_CAPACITY), .TILE_CAPACITY({TILE_CAPACITY})) assemble ("),
           ("        logic [31:0] samples[3];", """        logic [31:0] samples[3];
        logic [16:0] scratch_tile_length;
        logic scratch_tile_error;
        assign tile_length[t] = scratch_tile_length[15:0];
        assign tile_error[t] = scratch_tile_error || scratch_tile_length[16];"""),
           ("        av1_camera_buffered_autoborders engine (",
            f"        av1_camera_buffered_autoborders #(.CAPACITY({TILE_CAPACITY})) engine ("),
           (".tile_length(tile_length[t]), .tile_error(tile_error[t])", ".tile_length(scratch_tile_length), .tile_error(scratch_tile_error)"))
    update("codec-rtl/prores_av1_output_stage_shared.sv",
           ("output logic [16:0] done_bytes,", "output logic [17:0] done_bytes,"),
           ("logic [16:0] length[2];", "logic [17:0] length[2];"),
           ("logic [16:0] writer_bytes;", "logic [17:0] writer_bytes;"),
           ("+ 25'h10000 <=", f"+ 25'h{CAPACITY:x} <="))
    update("codec-rtl/prores_two_slot_lane.sv",
           ("logic [16:0] stage_bytes;", "logic [17:0] stage_bytes;"),
           ("command.output_capacity >= 65536;", f"command.output_capacity == 32'd{CAPACITY};"),
           ("{15'd0, stage_bytes}", "{14'd0, stage_bytes}"))
    update("codec-rtl/prores_host_slot_lane.sv", ("OutputBytes = 64'h10000;", f"OutputBytes = 64'h{CAPACITY:x};"))
    update("prepared/native_dma/hawkeye_dma_slot_reservation.sv",
           ("OUTPUT_BYTES = 32'h0001_0000;", f"OUTPUT_BYTES = 32'd{CAPACITY};"))
    update("prepared/native_dma/hawkeye_dma_c2h_top.sv", ("CAPS: bar_readdata = 32'd1;", f"CAPS: bar_readdata = 32'h{wide_caps:08x};"))
    return sources


def paired_sources(control):
    verify = run_path(str(HAWKEYE / "tests/prores-lt-functional/audit_timing.py"))["verify_sources"]
    parent = verify(control / "fit-project", "p1")
    if verify(control / "model-project", "p1") != parent:
        raise ValueError("expected matching source-verified fit and model parents")
    prepar = {}
    for kind in DECKS:
        prepar[kind] = json.loads((control / kind / "preparation.json").read_text())
    direct = [{name: value for name, value in prepar[kind]["direct_files"].items() if name != QSF} for kind in DECKS]
    if direct[0] != direct[1]:
        raise ValueError("parent fit and model source hashes differ outside their QSF")
    return parent, prepar, verify


def verified_linux_inputs(control, identity):
    linux = control / "linux-module"
    expected = identity["linux_source_sha256"]
    spec = identity["firmware"]
    if any(Path(name).name != name for name in (*expected, spec["name"])):
        raise ValueError("invalid P1 Linux source or firmware filename")
    host = {name: (linux / name).read_bytes() for name in expected}
    firmware = (linux / spec["name"]).read_bytes()
    if ({name: sha(data) for name, data in host.items()} != expected or
            sha(firmware) != spec["sha256"] or len(firmware) != spec["bytes"]):
        raise ValueError("the P1 Linux paired source or firmware differs")
    return host, firmware


def write_profile(control, output, prepar, verify, identity, rtl, host, firmware, *, auxiliary_files=None,
                  fit_qsf=None):
    if rtl.keys() - prepar["fit-project"]["direct_files"].keys():
        raise ValueError("a changed RTL file is absent from the active P1 source manifest")
    auxiliary_files = auxiliary_files or {}
    if auxiliary_files.keys() & prepar["fit-project"]["direct_files"].keys():
        raise ValueError("an auxiliary file must not replace an existing P1 source")
    if fit_qsf is not None and identity.get("fit_qsf_sha256") != sha(fit_qsf):
        raise ValueError("the replacement P1 fit QSF is absent from the profile identity")
    parent, wide_caps, firmware_name = identity["parent"], identity["c2h_caps"], identity["firmware"]["name"]
    base = sha(canonical(identity))
    with TemporaryDirectory(prefix="p1-av1-wide-", dir=output.parent) as temp:
        stage_root = Path(temp) / output.name
        stage_root.mkdir()
        for kind in DECKS:
            deck = stage_root / kind
            prep = prepar[kind]
            for name, pinned in prep["direct_files"].items():
                data = rtl.get(name, (control / kind / name).read_bytes())
                if name == TOP:
                    data = replace(data.decode(), parent, base).encode()
                if name == QSF:
                    data = re.sub(rb"(?m)^set_global_assignment -name LAST_QUARTUS_VERSION .*\n", b"", data)
                    if sha(data) != pinned:
                        raise ValueError("the stable QSF differs from the verified P1 parent")
                    if kind == "fit-project" and fit_qsf is not None:
                        data = fit_qsf
                target = deck / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                prep["direct_files"][name] = sha(data)
            for name, data in auxiliary_files.items():
                target = deck / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                prep["direct_files"][name] = sha(data)
            prep.update(expected_base_id=base, predecessor_base_id=parent, base_id_preimage=identity)
            (deck / "preparation.json").write_text(json.dumps(prep, indent=2) + "\n")
            if verify(deck, "p1") != base:
                raise ValueError("the staged wide deck identity differs")
        linux = stage_root / "linux-module"
        linux.mkdir()
        for name, data in {**host, firmware_name: firmware}.items():
            (linux / name).write_bytes(data)
        manifest = {"base_id": base, "source_identity": identity,
                    "preparation_sha256": {kind: sha((stage_root / kind / "preparation.json").read_bytes()) for kind in DECKS},
                    "linux_profile": {"seconds": 3, "keyframe_policy": "all-intra", "expected_c2h_caps": f"0x{wide_caps:08x}",
                                      "firmware_name": f"hawkeye/{firmware_name}"},
                    "full_p1_board_top_replay": False, "routed_timing": False, "physical_hardware": False}
        (stage_root / "profile.json").write_text(json.dumps(manifest, indent=2) + "\n")
        (linux / "host-source.json").write_text(json.dumps(manifest, indent=2) + "\n")
        stage_root.rename(output)
    return manifest


def stage(control, packets, oracle, output):
    parent, prepar, verify = paired_sources(control)
    if parent not in (P1_BASE, PROGRESSIVE_PARENT):
        raise ValueError("expected a source-verified paired 64 KiB P1 stripe parent")
    wide_caps = PROGRESSIVE_WIDE_CAPS if parent == PROGRESSIVE_PARENT else WIDE_CAPS
    firmware = firmware_bundle(packets, oracle)
    host = linux_sources(firmware, wide_caps)
    rtl = rtl_sources(control / "fit-project", wide_caps)
    identity = {"parent": parent, "scope": "P1 q120 paired 128 KiB slot and Linux ABI", "packet_capacity_bytes": CAPACITY,
                "tile_capacity_bytes": TILE_CAPACITY, "c2h_caps": wide_caps,
                "rtl_changes_sha256": {name: sha(data) for name, data in rtl.items()},
                "linux_source_sha256": {name: sha(data) for name, data in host.items()},
                "firmware": {"name": FIRMWARE, "sha256": sha(firmware), "bytes": len(firmware)}}
    return write_profile(control, output, prepar, verify, identity, rtl, host, firmware)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("p1_stripe", "packets", "camera_obu", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    if args.output.exists():
        parser.error("the output directory must be new")
    print(stage(args.p1_stripe, args.packets, args.camera_obu, args.output)["base_id"])


if __name__ == "__main__":
    main()
