#!/usr/bin/env python3
"""Check both P1 ABI profiles using bounded kernel-source and RTL simulations."""

import argparse
import json
from os import devnull
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess

from replay_wide_av1_transport import CAPACITY, HAWKEYE, P1_BASE, digest, replace
from stage_p1_q118_av1 import PARENT as Q118_PARENT, Q118_CAPS
from stage_p1_wide_av1 import HOST_PROFILE, PROFILE_DIR, PROGRESSIVE_PARENT, PROGRESSIVE_WIDE_CAPS, WIDE_CAPS


TRANSCODER = HAWKEYE / "transcoder"
HOST = "hawkeye_paced_two_slot_linux.h"
LEGACY_CAPACITY = 65536


def check_host(wide, work, wide_caps):
    def profile_function(path, name):
        text = path.read_text()
        body = re.search(r"static int duplex_profile_ready\(void __iomem \*bar\)\n\{.*?\n\}", text, re.S)
        if not body:
            raise ValueError("the Linux capability check is missing")
        return replace(body[0], "duplex_profile_ready", name)

    profiles = json.loads((PROFILE_DIR / "profiles.json").read_text())
    origin = profiles[HOST_PROFILE]["sources"][HOST]
    legacy = PROFILE_DIR / origin["path"]
    if digest(legacy) != origin["sha256"]:
        raise ValueError("the legacy Linux capability check differs from its source profile")
    source = work / "profile.c"
    wide_variants = ", ".join(f"0x{value:08x}U" for value in (WIDE_CAPS, PROGRESSIVE_WIDE_CAPS, Q118_CAPS))
    source.write_text(f"""#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#define __iomem
#define HK_MAX_INPUT 0x003fff80U
#define HAWKEYE_PAYLOAD_C2H_CAPS 0x488
#define HAWKEYE_PAYLOAD_C2H_WIDE_CAPS 0x{wide_caps:08x}U
#define DUPLEX_CSR_CAPS 0x6b
#define DUPLEX_SLOT_CAPS 0x48530101U
#define CSR_ID 0x00
#define CSR_GENERATION 0x01
#define CSR_PERSONA 0x02
#define CSR_EPOCH_A 0x69
typedef uint32_t u32;
static u32 live_caps;
static const u32 wide_variants[] = {{ {wide_variants} }};
static u32 readl(void *reg) {{ (void)reg; return live_caps; }}
static int payload_limit(void *bar, u32 *limit) {{ (void)bar; *limit = HK_MAX_INPUT; return 0; }}
static int mailbox_xfer(void *bar, int write, int csr, u32 *value) {{
    (void)bar;
    if (write) return -EIO;
    *value = csr == CSR_ID ? 0x48534331U : csr == DUPLEX_CSR_CAPS ? DUPLEX_SLOT_CAPS : csr == CSR_EPOCH_A ? 0 : 1;
    return 0;
}}
""" + profile_function(legacy, "legacy_ready") + "\n" + profile_function(wide, "wide_ready") + """
int main(void) {
    void *bar = (void *)(uintptr_t)0x1000;
    live_caps = 1;
    if (legacy_ready(bar) || wide_ready(bar) != -ENODEV) return 1;
    live_caps = HAWKEYE_PAYLOAD_C2H_WIDE_CAPS;
    if (wide_ready(bar) || legacy_ready(bar) != -ENODEV) return 2;
    live_caps = HAWKEYE_PAYLOAD_C2H_WIDE_CAPS ^ 0x00010000U;
    if (wide_ready(bar) != -ENODEV || legacy_ready(bar) != -ENODEV) return 3;
    for (unsigned i = 0; i < sizeof(wide_variants) / sizeof(wide_variants[0]); i++) {
        live_caps = wide_variants[i];
        if (live_caps != HAWKEYE_PAYLOAD_C2H_WIDE_CAPS &&
            (wide_ready(bar) != -ENODEV || legacy_ready(bar) != -ENODEV)) return 4;
    }
    return 0;
}
""")
    binary = work / "profile"
    subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", source, "-o", binary], check=True)
    subprocess.run([binary], check=True)
    return {"legacy_driver_legacy_image": "pass", "wide_driver_wide_image": "pass",
            "legacy_driver_wide_image": "rejected", "wide_driver_legacy_image": "rejected",
            "wrong_capacity_capability": "rejected", "other_wide_variant": "rejected", "directed_test_sha256": digest(source)}


def check_scheduler(module, work, firmware):
    mock = TRANSCODER / "bench/native_dma/slots/host/hawkeye_paced_two_slot_test.c"
    staged_mock = work / mock.name
    staged_mock.write_bytes(mock.read_bytes())
    binary = work / "paced-two-slot-test"
    scheduler = module / "hawkeye_paced_two_slot.c"
    subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-I", module, staged_mock, scheduler, "-o", binary], check=True)
    base = [binary, module / firmware, devnull]
    positive = subprocess.check_output([*base, "--all-keyframes"], text=True)
    if not positive.startswith("pictures=19200 ") or "all blocked unsafe ACK/release" not in positive:
        raise ValueError(positive)
    negative = subprocess.run(base, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if not negative.returncode or "!hk_scheduler_init(&state, config)" not in negative.stdout:
        raise ValueError("the staged all-intra scheduler accepted the old keyframe cadence")
    return {"simulated_all_intra_pictures": 19200, "old_keyframe_cadence_rejected": True,
            "mock_source_sha256": digest(mock), "scheduler_source_sha256": digest(scheduler),
            "mock_output": positive.splitlines()}


def check_gate(tool, env, deck, capacity, work):
    top = "frame_gate_two_slots_tb"
    original = (TRANSCODER / f"{top}.sv").read_text()
    test = replace(original, "    frame_gate_two_slots dut (.*);",
                   f"    frame_gate_two_slots #(.OUTPUT_BYTES(64'd{capacity})) dut (.*);")
    test = replace(test, "command.output_capacity = 65536;", f"command.output_capacity = 32'd{capacity};")
    for size in (88, 89):
        test = replace(test, f"32'd{size}", f"32'd{capacity}", count=2)
    test = replace(test, "32'd65537", f"32'd{capacity + 1}")
    test = replace(test, "        form(2, 1);", f"""        form(1, 1);
        command.output_capacity = 32'd{capacity + 1};
        submit();
        retire(1, BAD_BUFFER, 0);

        form(2, 1);""")
    forced = work / f"{top}.sv"
    forced.write_text(test)
    obj = work / "obj"
    run = [tool, "--binary", "--timing", "--assert", "-j", "1", "-Wall", "-Wno-DECLFILENAME", "-Wno-PINCONNECTEMPTY", "-Wno-BLKSEQ",
           "-Wno-UNUSEDSIGNAL", "-Wno-UNUSEDPARAM", "-Wno-TIMESCALEMOD", "--Mdir", obj, "--top-module", top,
           deck / "rtl/support/hawkeye_frame_pkg.sv", deck / "codec-rtl/frame_gate_two_slots.sv", forced]
    with work.joinpath("gate-build.log").open("w") as log:
        subprocess.run(run, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    proof = subprocess.run([obj / f"V{top}"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if proof.returncode or "PASS two-slot admission, address bounds, fenced in-order publication, leases and stream reset" not in proof.stdout:
        raise ValueError(proof.stdout)
    return {"exact_slot_both_parities_fenced": True, "oversize_descriptor_rejected": True,
            "oversize_result_rejected": True, "directed_test_sha256": digest(forced)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("old_profile", "wide_profile", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.output.resolve()
    work.mkdir(mode=0o700)
    verify = run_path(str(HAWKEYE / "tests/prores-lt-functional/audit_timing.py"))["verify_sources"]
    legacy_deck = args.old_profile / "model-project"
    wide_deck = args.wide_profile / "model-project"
    manifest = json.loads((args.wide_profile / "profile.json").read_text())
    if manifest["linux_profile"].get("keyframe_policy") != "all-intra":
        raise ValueError("the wide profile must declare the all-intra scheduler contract")
    wide_base = manifest["base_id"]
    parent = manifest["source_identity"]["parent"]
    wide_caps = {P1_BASE: WIDE_CAPS, PROGRESSIVE_PARENT: PROGRESSIVE_WIDE_CAPS, Q118_PARENT: Q118_CAPS}[parent]
    if verify(legacy_deck, "p1") != P1_BASE or verify(wide_deck, "p1") != wide_base:
        raise ValueError("the profile decks differ from their exact staging identities")
    c2h = "prepared/native_dma/hawkeye_dma_c2h_top.sv"
    if ("CAPS: bar_readdata = 32'd1;" not in (legacy_deck / c2h).read_text() or
            f"CAPS: bar_readdata = 32'h{wide_caps:08x};" not in (wide_deck / c2h).read_text()):
        raise ValueError("the C2H capability readback differs from the matched driver constants")
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    env = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"](tool)
    module = args.wide_profile.resolve() / "linux-module"
    result = {"scope": "Three-second P1 wide profile compatibility and directed frame gate checks",
              "physical_hardware": False, "legacy_base_id": P1_BASE,
              "wide_base_id": wide_base,
              "host_compatibility": check_host(module / HOST, work, wide_caps),
              "scheduler_mock": check_scheduler(module, work, manifest["source_identity"]["firmware"]["name"]), "gates": {}}
    for name, profile, cap in (("legacy", args.old_profile, LEGACY_CAPACITY), ("wide", args.wide_profile, CAPACITY)):
        directory = work / name
        directory.mkdir()
        result["gates"][name] = check_gate(tool, env, profile.resolve() / "model-project", cap, directory)
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
