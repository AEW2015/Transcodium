#!/usr/bin/env python3
"""Test a fitted HawkEye codec SOF and restore the original volatile image."""

import argparse
from datetime import datetime, timezone
import fcntl
from hashlib import file_digest, sha256 as hash_bytes
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import time

from farm_bar0_smoke import CODEC_FILES, frame_paths


HERE = Path(__file__).resolve().parent
WORKTREE = Path(os.environ.get("HAWKEYE_LAB_WORKTREE", HERE.parents[1])).resolve()
WORKSPACE = WORKTREE.parent
CAMPAIGN_TCL = Path(os.environ.get("HAWKEYE_LAB_TCL", HERE)).resolve()
FARM_HOST = os.environ.get("HAWKEYE_FARM_HOST", "")
FARM_IDENTITY = os.environ.get("HAWKEYE_FARM_IDENTITY")
FARM_SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]
if FARM_IDENTITY:
    FARM_SSH.extend(("-o", "IdentitiesOnly=yes", "-i", str(Path(FARM_IDENTITY).expanduser())))
FARM_SSH.extend(("--", FARM_HOST))
FARM_BUNDLE = "/root/hawkeye-bench"
FARM_HELPER = f"{FARM_BUNDLE}/farm_bar0_smoke.py"
ROUTE_ROOT = "/root/hawkeye-bench-routes"
EXTRA_ROOT = "/root/hawkeye-bench-extra"
HEVC_24_ROOT = "/root/hawkeye-bench-hevc24"
HEVC_24_PERSONAS = {2, 8, 9}
WIDE_PRORES_ROOT = "/root/hawkeye-bench-wide"
WIDE_PRORES_ROUTES = {(2560, 1440): "prores-av1-1440p", (3840, 2160): "prores-av1-uhd"}
WAVE2_FARM_ROOT = "/root/hawkeye-bench-1440-wave2"
PAYLOAD_HELPER = "/root/hawkeye-payload/farm_payload_smoke.py"
PAYLOAD_COMMAND = ["/usr/bin/python3", "-IB", PAYLOAD_HELPER]
DUPLEX_HELPER = "/root/hawkeye-paced-duplex/farm_duplex_capture.py"
DMA_TRANSPORTS = {"payload", "duplex", "stretch40", "fixed-native"}
PAYLOAD_HOLD = Path.home() / ".cache/quartus-jtag/arria10.payload-hold"
INGRESS_MAILBOX_BASES = {
    "83bc05b5ae8eb8dd55487190706d81d727d806795ffe82cc86ee748a7c132ea1",
    "316c61446eccb34f9b8821af09959ff0c9ff370a93edba935b6fff16f519aaf9",
}
INGRESS_DIAGNOSTIC_BASES = {
    "7f9a67eab72f7d61a8a730f1f97e1277dddf0b355796fb084588517c5b02dedf",
    *INGRESS_MAILBOX_BASES,
}
HEVC_UHD_PREFIX_IMAGE = "bf39c0205dc2e78f1e68ea2c18f2e6b41f0d3f03754c255a2efcd42eb7f41986"
HEVC_PCM_1080_PREFIX_IMAGES = {
    8: {
        "12bd185999386292d301b1c82a2e665417aa46f0bdbd7bfafe854ab6aad523e6",
        "cf6b2cca527cbd9a8a1eb3e86666a29cd91c0e4b036806a00e07e8b8676bdbcf",
        "6e569ae9df1638a7d3a59ad4c33b39f8a0faa36a6c7090b968c88e41765c5fe9",
    },
    9: {"b710989243a65a5c375c845e27e5a117478a0829d849c6ae303bc1cc45ee20da"},
}
ROUTE_PROFILES = {2: ("hevc-av1", 15), 3: ("prores-avc", 6), 4: ("prores-hevc", 6),
                  5: ("avc-av1", 7), 6: ("avc-avc", 6), 7: ("avc-hevc", 6),
                  8: ("hevc-avc", 6), 9: ("hevc-hevc", 15)}
WIDE_PROFILES = {10: ("hevc-av1-1440p", 6), 11: ("hevc-av1-uhd", 6), 12: ("avc-av1-1440p", 6)}
WAVE2_ROUTES = {
    3: ("prores-avc", 6), 4: ("prores-hevc", 6), 6: ("avc-avc", 6), 7: ("avc-hevc", 6),
    8: ("hevc-avc", 18), 9: ("hevc-hevc", 18), 12: ("avc-av1", 6),
}


def sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def mounted(path):
    return str(Path("/workspace") / path.resolve().relative_to(WORKSPACE))


def bundle_geometry(bundle):
    return tuple(json.loads((bundle / "manifest.json").read_text()).get("output_size", [1920, 1080]))


def farm_counts(persona, geometry):
    if persona == 1 and geometry in WIDE_PRORES_ROUTES:
        return (6,)
    if persona == 1 and geometry == (1920, 1080):
        return (1, 6)
    if geometry == (2560, 1440) and persona in WAVE2_ROUTES:
        return (WAVE2_ROUTES[persona][1],)
    if geometry == (1920, 1080) and persona in ROUTE_PROFILES:
        fixed_count = ROUTE_PROFILES[persona][1]
        return (fixed_count, 24) if persona in HEVC_24_PERSONAS else (fixed_count,)
    return ()


def check_inputs(image, bundle, count, persona):
    fit = image.with_suffix(".fit.summary")
    if image.suffix != ".sof" or not image.stat().st_size:
        raise ValueError("Expected a nonempty candidate SOF")
    report = fit.read_text()
    if "Successful" not in report or "10AX048E4F29E3SG" not in report:
        raise ValueError("The Fitter summary does not confirm the exact HawkEye device and a successful fit")
    archived = WORKSPACE / "hawkeye-native-validation-2de69ca/pcie-native-sg/build/pcie-native-sg.crXYHJNl/output_files/hawkeye_pcie_native.sof"
    if sha256(archived) != "09e36359a15b78931f86d10afa7df67ea8441f85c68e274f9e423f3d15454c67":
        raise ValueError("The pinned pre-test SRAM image is unavailable for restoration")
    manifest = json.loads((bundle / "manifest.json").read_text())
    if manifest.get("persona_id", 1) != persona or len(manifest["frames"]) < count:
        raise ValueError("The replay bundle does not match the selected persona or count")
    suffix = CODEC_FILES[persona][1]
    geometry = manifest.get("output_size", [1920, 1080])
    layout = "av1"
    if suffix != "obu":
        if geometry not in ([1920, 1080], [2560, 1440]):
            raise ValueError("Unsupported PCM output geometry")
        layout = "pcm1440" if geometry == [2560, 1440] else "pcm1080"
    rows = []
    for sequence, frame in enumerate(manifest["frames"][:count]):
        packet, oracle = frame_paths(bundle, persona, sequence)
        oracle_hash = sha256(oracle)
        if sha256(packet) != frame["input_sha256"] or oracle_hash != frame["output_sha256"]:
            raise ValueError(f"The replay input or encoded oracle changed at picture {sequence}")
        rows.append((mounted(packet), oracle_hash, frame["pts"], frame.get("dts", frame["pts"]),
                     int(bool(frame.get("random_access", sequence == 0))), layout, suffix))
    return rows


def farm_preflight(output, phase, attempts=1):
    if not FARM_HOST:
        raise ValueError("Set HAWKEYE_FARM_HOST to the bench SSH destination")
    with (HERE / "farm_bar0_smoke.py").open("rb") as script, (output / f"farm-{phase}.log").open("wb") as log:
        for attempt in range(attempts):
            script.seek(0)
            result = subprocess.run([*FARM_SSH, "/usr/bin/python3", "-B", "-", "preflight"],
                                    stdin=script, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
            log.write(result.stdout)
            if result.returncode == 0:
                for line in result.stdout.decode().splitlines():
                    if line.startswith("HAWKEYE_PREFLIGHT "):
                        return json.loads(line.split(" ", 1)[1])
            if attempt + 1 < attempts:
                time.sleep(2)
    raise RuntimeError(f"The farm PCIe preflight failed during {phase}")


def farm_transport(output, count, persona, geometry=(1920, 1080)):
    bundle, helper = FARM_BUNDLE, FARM_HELPER
    smoke_args = ["--count", str(count)]
    wide_prores = WIDE_PRORES_ROUTES.get(geometry) if persona == 1 else None
    wave2 = geometry == (2560, 1440) and persona in WAVE2_ROUTES
    if wave2:
        bundle = WAVE2_ROUTES[persona][0]
        helper = f"{WAVE2_FARM_ROOT}/farm_bar0_smoke.py"
        smoke_args = []
    elif wide_prores:
        bundle = f"{WIDE_PRORES_ROOT}/{wide_prores}"
        helper = f"{WIDE_PRORES_ROOT}/farm_bar0_smoke.py"
    elif persona != 1:
        if persona in HEVC_24_PERSONAS and geometry == (1920, 1080) and count == 24:
            root = HEVC_24_ROOT
        else:
            root = ROUTE_ROOT if persona <= 4 else EXTRA_ROOT
        bundle = f"{root}/{ROUTE_PROFILES[persona][0]}"
        helper = f"{root}/farm_bar0_smoke.py"

    def run(operation, *args):
        command = [*FARM_SSH, "sudo", "-n", "/usr/bin/python3", "-IB", helper, operation, bundle, *args]
        with (output / f"farm-{operation}.log").open("wb") as log:
            return subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=1500).returncode

    if run("info") != 0 or "HAWKEYE_BAR0_INFO_PASS" not in (output / "farm-info.log").read_text():
        if persona in (1, 2) and not wide_prores:
            print("The farm identity check failed. Continuing through the FPGA JTAG mailbox.", flush=True)
            return "jtag"
        print("The farm identity check failed for the selected replay bundle.", flush=True)
        return "farm_fail"
    if run("smoke", *smoke_args) != 0:
        return "farm_fail"
    result = (output / "farm-smoke.log").read_text()
    if "HAWKEYE_BAR0_SMOKE_PASS" not in result or result.count("FRAME_EXACT") != count:
        return "farm_fail"
    print(result, end="", flush=True)
    return "farm_pass"


def write_table(path, rows):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            fields = [str(field) for field in row]
            if any("\n" in field or "\t" in field or "\r" in field for field in fields):
                raise ValueError("A replay field contains a case table delimiter")
            stream.write("\t".join(fields) + "\n")


def ensure_payload_idle():
    if PAYLOAD_HOLD.exists():
        evidence = PAYLOAD_HOLD.read_text().strip()
        raise RuntimeError(f"HawkEye DMA retirement is unverified. Preserve SRAM and clocks. Evidence: {evidence}")


def hold_payload(output):
    with PAYLOAD_HOLD.open("x") as pending:
        pending.write(f"{output}\n")


def payload_command(seconds):
    if seconds is None:
        return PAYLOAD_COMMAND
    return ["/usr/bin/python3", "-IB", DUPLEX_HELPER, "--seconds", str(seconds)]


def payload_transport(output, image_hash, classify, seconds=None, fixed_replay=None):
    args = payload_command(seconds) if fixed_replay is None else fixed_replay[0]
    command = [*FARM_SSH, "sudo", "-n", *args]
    hold_payload(output)
    try:
        if seconds is None:
            log_path = output / "farm-payload.log"
            with log_path.open("xb") as log:
                result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=120)
        else:
            name = f"duplex-{seconds}" if fixed_replay is None else fixed_replay[1]
            timeout = seconds + (110 if fixed_replay is None else 130)
            log_path = output / f"{name}.log"
            with log_path.open("xb") as log, (output / f"{name}.bin").open("xb") as capture:
                result = subprocess.run(command, stdout=capture, stderr=log, timeout=timeout)
            if fixed_replay is not None:
                (output / f"{name}.exit").write_text(f"{result.returncode}\n")
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"HawkEye DMA retirement is unverified: {error}", flush=True)
        return "payload_hold"
    outcome = classify(log_path.read_text(errors="replace"), result.returncode, image_hash)
    if outcome in ("payload_pass", "payload_fail_safe"):
        PAYLOAD_HOLD.unlink()
    return outcome


def transport_decision(output, count, persona, transport, image_hash=None, classifier=None, geometry=(1920, 1080),
                       seconds=None, pio_inputs=None, fixed_replay=None, pr_plan=None):
    try:
        if transport in DMA_TRANSPORTS:
            outcome = payload_transport(output, image_hash, classifier, seconds, fixed_replay)
        elif transport == "hevc-pio":
            from hevc_pio_capture import run as run_hevc_pio

            bundle, baseline_hash = pio_inputs
            outcome = run_hevc_pio(FARM_SSH, output, bundle, seconds, image_hash, baseline_hash)
        elif transport == "pr-playlist":
            from pr_playlist_capture import replay

            outcome = replay(FARM_SSH, output, pr_plan)
        else:
            outcome = farm_transport(output, count, persona, geometry) if transport == "farm" else "jtag"
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"Farm runner failed: {error}", flush=True)
        outcome = "payload_hold" if transport in DMA_TRANSPORTS else "farm_fail"
    decision = output / "transport-result.pending"
    decision.write_text(outcome + "\n")
    decision.rename(output / "transport-result.txt")


def programmer_command(launcher):
    board = launcher["BOARDS"]["arria10"]
    node = launcher["usb_node"](board)
    return ["docker", "run", "--rm", "--init", "--network", "none", "--device", f"{node}:{node}:rw",
            "--mount", f"type=bind,src={WORKSPACE},dst=/workspace", "--workdir", "/workspace",
            "--entrypoint", "/bin/bash", launcher["IMAGE"], "-euc", launcher["CONTAINER_COMMAND"],
            "hawkeye-codec-bench", board.jtag_id, "quartus_stp", ""]


def verify_restore(command, output, log_text, farm_before):
    if "HAWKEYE_PAYLOAD_PRESERVE_SRAM_AND_CLOCKS" in log_text and not PAYLOAD_HOLD.exists():
        hold_payload(output)
    ensure_payload_idle()
    if "RESTORE_NATIVE_SRAM_LINK_PASS" not in log_text:
        with (output / "restore-emergency.log").open("wb") as restore:
            subprocess.run([*command, "-t", mounted(CAMPAIGN_TCL / "restore_native_sram.tcl")],
                           stdout=restore, stderr=subprocess.STDOUT, check=True)
        raise RuntimeError("The campaign required emergency SRAM restoration. Inspect the clock and link logs.")
    if farm_preflight(output, "after", attempts=3) != farm_before:
        raise RuntimeError("The restored farm PCIe state differs from the original preflight")
    print("HAWKEYE_FARM_PCIE_RESTORED", flush=True)


def check_duplex_timing(image, image_hash, timing_receipt):
    reviewed = json.loads(timing_receipt.read_text())
    report = image.with_suffix(".sta.summary")
    if (reviewed.get("routed_timing_pass") is not True or reviewed.get("sof_sha256") != image_hash or
            reviewed.get("sta_summary_sha256") != sha256(report)):
        raise ValueError("The duplex timing receipt must verify the exact SOF and TimeQuest summary")
    details = report.read_text()
    for kind in ("Setup", "Hold", "Recovery", "Removal", "Minimum Pulse Width"):
        slack = re.findall(rf"^Type\s+: {kind} \S.*\nSlack\s+: (-?\d+\.\d+)", details, re.M)
        if not slack or min(map(float, slack)) < 0:
            raise ValueError(f"The duplex candidate needs verified routed {kind.lower()} timing")


def stretch40_replay(image, bundle, timing_receipt, profile):
    companion = WORKTREE / "build/hawkeye-bench/native-two-slot-paced-stretch40-farm-v1"
    sys.path.insert(0, str(companion))
    from generate_farm_stretch40_install import reviewed_artifacts
    from stretch40_protocol import digest, firmware_assets
    from verify_farm_stretch40_capture import campaign_profile

    reviewed_artifacts(image, timing_receipt)
    benches = companion.parent
    if profile == "held-out":
        firmware_path = benches / "native-two-slot-paced/final-module/prores-av1-6.hwp"
    else:
        firmware_path = benches / (
            "native-two-slot-paced-stretch40-v1/high-detail-fixture/prores-av1-high-detail-6.hwp")
    assets = firmware_assets(firmware_path.read_bytes(), profile)
    manifest = json.loads((bundle / "manifest.json").read_text())
    if len(assets) != 6 or len(manifest["frames"]) != 6:
        raise ValueError("The fixed 40 Hz profile requires six source pictures")
    for entry, (packet, oracle) in zip(manifest["frames"], assets, strict=True):
        if (entry["input_sha256"], entry["output_sha256"]) != (digest(packet), digest(oracle)):
            raise ValueError("The 40 Hz bundle does not match the approved firmware")
    return campaign_profile(profile)


def require_active_farm_command(command):
    listing = subprocess.check_output([*FARM_SSH, "sudo", "-n", "-l"], text=True, timeout=20)
    exact = " ".join(command)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%SZ")
    for line in listing.splitlines():
        allowed = re.search(r"\(root\) NOTAFTER=(\d{14}Z) NOPASSWD: (.*)$", line)
        if allowed and timestamp < allowed[1] and exact in allowed[2].split(", "):
            return
    raise PermissionError("the selected fixed profile has no active farm grant")


def native_fixed_replay(image, bundle, timing_receipt, profile_name, persona, geometry, count, seconds, tooling=None):
    companion = WORKTREE / "build/hawkeye-integration/pcm-two-slot-native-dma-v1"
    if tooling is None:
        sys.path.insert(0, str(companion))
        import stage_fixed_farm as tooling
    from native_dma.slots.host.farm_duplex_capture import classify_transport

    profile = tooling.PROFILES[profile_name]
    expected_geometry = {15: (3840, 2160), 24: (2560, 1440), 32: (1920, 1080)}[profile.fps]
    if ((persona, geometry, count) != (profile.persona, expected_geometry, profile.group) or
            seconds not in profile.seconds or timing_receipt is None):
        raise ValueError("the geometry, fixture or duration differs from the fixed native profile")
    tooling.timing_pass(image, timing_receipt, profile)
    assets = companion / profile.source_dir
    fixture = assets / profile.fixture
    source = json.loads((assets / "host-source.json").read_text())
    if sha256(fixture) != source["sources"][fixture.name]:
        raise ValueError("native firmware differs from its staged digest")
    payload = memoryview(fixture.read_bytes())
    header, expected_magic = profile.firmware_layout
    magic, *fields = header.unpack_from(payload)
    sizes, flags = fields[:count * 2], fields[count * 2:]
    if magic != expected_magic or header.size + sum(sizes) != len(payload):
        raise ValueError("the native firmware header differs from the fixed profile")
    if profile.explicit_gop_flags:
        manifest_path = bundle / "manifest.json"
        if sha256(manifest_path) != source["fixture_manifest_sha256"]:
            raise ValueError("the native PCM fixture manifest differs from the fixed profile")
        frames = json.loads(manifest_path.read_text())["frames"]
        if flags != [int(frame[key]) for key in ("random_access", "keyframe") for frame in frames]:
            raise ValueError("the native firmware GOP flags differ from the fixed profile")
    offset = header.size
    for index in range(count):
        paths = frame_paths(bundle, persona, index)
        for track, path in enumerate(paths):
            end = offset + sizes[index + track * count]
            if hash_bytes(payload[offset:end]).hexdigest() != sha256(path):
                raise ValueError(f"the replay fixture differs from native firmware at picture {index}")
            offset = end
    command = ["/usr/bin/python3", "-IB", f"/root/{profile.suffix}/farm_duplex_capture.py", "--seconds", str(seconds)]
    require_active_farm_command(command)
    return command, classify_transport


def run(image, bundle, output, count, transport, persona, seconds=None, timing_receipt=None, pio_receipt=None,
        stretch40_profile=None, ingress_diagnostics=False, ingress_prefix=False, output_prefix=False,
        fixed_profile=None, pr_plan_path=None, fixed_native_tools=None):
    classifier = None
    pio_inputs = None
    fixed_replay = None
    pr_plan = None
    geometry = bundle_geometry(bundle)
    image_hash = sha256(image)
    if transport == "payload":
        from native_dma.payload_receipt import (FIXED_FARM_INPUT_BYTES, FIXED_FARM_INPUT_SHA256,
                                                FIXED_FARM_OUTPUT_BYTES, FIXED_FARM_OUTPUT_SHA256,
                                                classify_farm_payload)

        classifier = classify_farm_payload
        fixture = json.loads((bundle / "manifest.json").read_text())["frames"][0]
        if (fixture["input_sha256"], fixture["output_sha256"], fixture["input_bytes"], fixture["output_bytes"]) != (
                FIXED_FARM_INPUT_SHA256, FIXED_FARM_OUTPUT_SHA256, FIXED_FARM_INPUT_BYTES, FIXED_FARM_OUTPUT_BYTES):
            raise ValueError("The payload helper is pinned to a different ProRes fixture or AV1 oracle")
    elif transport == "duplex":
        from native_dma.paced_payload import approved_group
        from native_dma.slots.host.farm_duplex_capture import classify_transport

        if (persona, count, geometry) != (1, 6, (1920, 1080)) or seconds not in (3, 600) or timing_receipt is None:
            raise ValueError("Duplex requires the six-picture ProRes profile, fixed duration and routed timing receipt")
        check_duplex_timing(image, image_hash, timing_receipt)
        approved_group(bundle)
        classifier = classify_transport
    elif transport == "stretch40":
        if ((persona, count, geometry, seconds) != (1, 6, (1920, 1080), 600) or timing_receipt is None or
                stretch40_profile not in ("held-out", "high-detail")):
            raise ValueError("40 Hz requires the fixed ProRes profile, ten minutes and a routed timing receipt")
        command, classifier = stretch40_replay(image, bundle, timing_receipt, stretch40_profile)
        require_active_farm_command(command)
        fixed_replay = command, f"stretch40-{stretch40_profile}"
    elif transport == "fixed-native":
        if fixed_profile is None:
            raise ValueError("the fixed native transport needs a profile")
        command, classifier = native_fixed_replay(
            image, bundle, timing_receipt, fixed_profile, persona, geometry, count, seconds, tooling=fixed_native_tools)
        fixed_replay = command, f"native-{fixed_profile}-{seconds}s"
    elif transport == "hevc-pio":
        from hevc_pio_capture import PROFILES, command as hevc_pio_command, validate_baseline

        profile = PROFILES.get(seconds)
        if profile is None or (persona, count, geometry) != (profile.persona, 24, profile.geometry) or pio_receipt is None:
            raise ValueError("HEVC pacing requires the fixed 24-picture profile, duration and matching board receipt")
        validate_baseline(pio_receipt, image, image_hash, bundle, seconds)
        pio_inputs = bundle, sha256(pio_receipt)
    elif transport == "pr-playlist":
        from pr_playlist_capture import COMMAND, plan_for_image

        if (persona, count, geometry) != (1, 6, (1920, 1080)) or pr_plan_path is None:
            raise ValueError("PR playlist requires the fixed common ProRes boot bundle and sealed playlist")
        pr_plan = plan_for_image(pr_plan_path, image)
        require_active_farm_command(COMMAND)
    rows = check_inputs(image, bundle, count, persona)
    if transport == "farm" and count not in farm_counts(persona, geometry):
        raise ValueError("The requested geometry, persona and count have no matching fixed farm replay")
    if ingress_diagnostics or ingress_prefix:
        prepared = json.loads((image.parent.parent / "preparation.json").read_text())
        base_id = prepared.get("expected_base_id")
        if (persona, geometry) != (8, (1920, 1080)) or transport not in ("farm", "jtag") or (
                base_id not in INGRESS_DIAGNOSTIC_BASES):
            raise ValueError("The HEVC ingress probe requires the exact diagnostic image and replay route")
        if ingress_prefix:
            if (transport, count) != ("jtag", 1) or base_id not in INGRESS_MAILBOX_BASES:
                raise ValueError("The prefix diagnostic requires the fixed mailbox probe and one JTAG picture")
    if output_prefix:
        allowed_pcm = (count, geometry) == (1, (2560, 1440)) and persona in (8, 9)
        allowed_1080 = ((count, geometry) == (1, (1920, 1080)) and
                        image_hash in HEVC_PCM_1080_PREFIX_IMAGES.get(persona, ()))
        allowed_uhd = (persona, count, geometry) == (11, 24, (3840, 2160)) and image_hash == HEVC_UHD_PREFIX_IMAGE
        if transport != "jtag" or not (allowed_pcm or allowed_1080 or allowed_uhd):
            raise ValueError("The JTAG output-prefix diagnostic needs an allowed HEVC input profile")
    if ingress_prefix or output_prefix:
        for index, row in enumerate(rows):
            _, oracle = frame_paths(bundle, persona, index)
            with oracle.open("rb") as stream:
                prefix = stream.read(64)
            rows[index] = row + (hash_bytes(prefix).hexdigest(), oracle.stat().st_size)
    launcher = runpy.run_path(str(WORKSPACE / "jtag-isolated.py"))
    bench_lock = launcher["LEGACY_LOCK"]
    cable_lock = Path.home() / ".cache/quartus-jtag/arria10.lock"
    cable_lock.parent.mkdir(mode=0o700, exist_ok=True)
    output.mkdir(parents=True)
    with bench_lock.open("a") as shared, cable_lock.open("a") as selected:
        try:
            fcntl.flock(shared, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(selected, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("The shared bench or HawkEye cable is in use") from error
        ensure_payload_idle()
        if transport in DMA_TRANSPORTS:
            args = payload_command(seconds) if fixed_replay is None else fixed_replay[0]
            with (output / "farm-payload-grant.log").open("xb") as grant:
                subprocess.run([*FARM_SSH, "sudo", "-n", "-l", *args], stdout=grant,
                               stderr=subprocess.STDOUT, check=True, timeout=20)
        elif transport == "hevc-pio":
            with (output / "farm-pio-grant.log").open("xb") as grant:
                subprocess.run([*FARM_SSH, "sudo", "-n", "-l", *hevc_pio_command(seconds)], stdout=grant,
                               stderr=subprocess.STDOUT, check=True, timeout=20)
        command = programmer_command(launcher)
        farm_before = farm_preflight(output, "before")
        cases = output / "jtag-replay.tsv"
        jtag_rows = rows if transport == "jtag" or persona == 2 else rows[:1]
        write_table(cases, jtag_rows)
        jtag_transport = "duplex" if transport in {"stretch40", "fixed-native"} else transport
        arguments = ["-t", mounted(CAMPAIGN_TCL / "hawkeye_codec_campaign.tcl"), mounted(image), image_hash,
                     mounted(output), str(persona), mounted(cases), jtag_transport]
        if output_prefix:
            arguments.append("output-prefix")
        elif ingress_prefix:
            arguments.append("ingress-prefix")
        elif ingress_diagnostics:
            arguments.append("ingress")
        log_path = output / "campaign.log"
        ready = output / "codec-ready"
        answer = output / "transport-result.txt"
        with log_path.open("wb") as log, subprocess.Popen(
            [*command, *arguments], stdout=log, stderr=subprocess.STDOUT,
        ) as process:
            while process.poll() is None:
                if ready.is_file() and not answer.exists():
                    transport_decision(output, count, persona, transport, image_hash, classifier, geometry, seconds,
                                       pio_inputs, fixed_replay, pr_plan)
                time.sleep(0.2)
            result = process.returncode
        log_text = log_path.read_text()
        verify_restore(command, output, log_text, farm_before)
        markers = ({"HAWKEYE_CODEC_PAYLOAD_EXACT"} if transport in DMA_TRANSPORTS else
                   {"HAWKEYE_CODEC_BAR0_EXACT", f"HAWKEYE_CODEC_JTAG_EXACT {len(jtag_rows)}"})
        if ingress_prefix:
            markers = {"HAWKEYE_CODEC_JTAG_PREFIX_MATCH", "HEVC_INGRESS_DUMP_PASS"}
        elif output_prefix:
            markers = {"HAWKEYE_CODEC_JTAG_PREFIX_MATCH"}
        matches = markers.intersection(log_text.splitlines())
        if result or not matches or (ingress_prefix and matches != markers):
            raise RuntimeError("The bench restored SRAM but did not verify a codec output")
        if pr_plan is not None:
            from pr_playlist_capture import collect

            receipt = collect(output, pr_plan_path, image)
            (output / "pr-playlist-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--transport", choices=("farm", "jtag", "payload", "duplex", "stretch40", "hevc-pio", "fixed-native", "pr-playlist"),
                        default="farm")
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--persona", type=int, choices=CODEC_FILES, default=1)
    parser.add_argument("--seconds", type=int, choices=(3, 8, 600), help="fixed paced capture duration")
    parser.add_argument("--timing-receipt", type=Path, help="reviewed routed timing receipt for the DMA image")
    parser.add_argument("--pio-receipt", type=Path, help="exact unpaced HEVC board receipt for the fixed fixture")
    parser.add_argument("--stretch40-profile", choices=("held-out", "high-detail"), help="fixed 40 Hz content profile")
    parser.add_argument("--pr-plan", type=Path, help="sealed common-base PR playlist")
    parser.add_argument("--fixed-profile", choices=("prores-av1", "pcm", "pcm-mixed", "pcm-hevc", "1440p", "uhd", "hevc", "hevc-uhd",
                                                     "hevc-avc", "hevc-hevc", "avc-av1", "avc-avc", "avc-hevc"),
                        help="reviewed native profile")
    ingress = parser.add_mutually_exclusive_group()
    ingress.add_argument("--ingress-diagnostics", action="store_true", help="dump the fixed HEVC diagnostic JTAG CSRs")
    ingress.add_argument("--ingress-prefix", action="store_true", help="check one output prefix and dump the HEVC diagnostics")
    ingress.add_argument("--output-prefix", action="store_true", help="check fixed-profile HEVC-input output prefixes over JTAG")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("the replay count must be positive")
    if args.transport == "payload" and (args.persona, args.count) != (1, 1):
        parser.error("the farm payload helper is pinned to the first ProRes-to-AV1 picture")
    if args.seconds is not None and args.transport not in ("duplex", "stretch40", "hevc-pio", "fixed-native"):
        parser.error("a capture duration requires a paced transport")
    if args.timing_receipt is not None and args.transport not in ("duplex", "stretch40", "fixed-native"):
        parser.error("a routed timing receipt requires duplex transport")
    if args.pio_receipt is not None and args.transport != "hevc-pio":
        parser.error("a PIO reference receipt requires HEVC PIO transport")
    if args.stretch40_profile is not None and args.transport != "stretch40":
        parser.error("a fixed 40 Hz profile requires stretch40 transport")
    if (args.fixed_profile is not None) != (args.transport == "fixed-native"):
        parser.error("the fixed native profile and transport must be selected together")
    if (args.pr_plan is not None) != (args.transport == "pr-playlist"):
        parser.error("the sealed PR plan and transport must be selected together")
    run(args.image.resolve(), args.bundle.resolve(), args.out.resolve(), args.count, args.transport, args.persona,
        args.seconds, args.timing_receipt, args.pio_receipt, args.stretch40_profile, args.ingress_diagnostics,
        args.ingress_prefix, args.output_prefix, args.fixed_profile, args.pr_plan)


if __name__ == "__main__":
    main()
