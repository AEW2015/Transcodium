#!/usr/bin/env python3
"""Stage a coherent HawkEye DMA smoke and verify its single-frame receipt."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil


FIXED_FARM_INPUT_SHA256 = "1b7a6042dd915b73772bbce2edba96109d86e62f62cc657025481eeea8dca4d6"
FIXED_FARM_OUTPUT_SHA256 = "da0887c85858a6d8e0c2e5f9b43ad3fcc57838d0b29ca1c05b046b9a2f18538f"
FIXED_FARM_INPUT_BYTES = 971369
FIXED_FARM_OUTPUT_BYTES = 1965


def sha256(path):
    hash_value = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            hash_value.update(block)
    return hash_value.hexdigest()


def matches(path, byte_count, expected):
    if path.stat().st_size != byte_count or sha256(path) != expected:
        raise ValueError(f"fixture hash or extent mismatch: {path}")


def stage(bundle, module, output):
    frame = json.loads((bundle / "manifest.json").read_text())["frames"][0]
    files = {
        "fixture.prores": (bundle / "frame-0.prores", frame["input_bytes"], frame["input_sha256"]),
        "oracle.obu": (bundle / "frame-0.obu", frame["output_bytes"], frame["output_sha256"]),
    }
    for path, size, expected in files.values():
        matches(path, size, expected)
    output.mkdir(parents=True)
    for filename, (path, _, _) in files.items():
        shutil.copyfile(path, output / filename)
    shutil.copyfile(module, output / "hawkeye_native_diag.ko")
    firmware_root = Path("hawkeye-payload") / frame["input_sha256"][:16]
    metadata = {
        "schema": 1,
        "fixture": frame,
        "source_manifest_sha256": sha256(bundle / "manifest.json"),
        "module_sha256": sha256(output / "hawkeye_native_diag.ko"),
        "firmware_root": str(firmware_root),
    }
    (output / "stage.json").write_text(json.dumps(metadata, indent=2) + "\n")
    root_module = Path("/root/hawkeye-bench/hawkeye_native_diag.ko")
    print("Administrator commands for the authorized, fitted payload image:")
    print(shlex.join(["sudo", "/usr/bin/install", "-D", "-m", "0600",
                      str(output / root_module.name), str(root_module)]))
    for filename in files:
        print(shlex.join(["sudo", "/usr/bin/install", "-D", "-m", "0644",
                          str(output / filename), str(Path("/lib/firmware") / firmware_root / filename)]))
    print(shlex.join(["sudo", "insmod", str(root_module), "bdf=0000:02:00.0",
                      f"fixture_name={firmware_root}/fixture.prores", f"oracle_name={firmware_root}/oracle.obu"]))
    print("cat /sys/module/hawkeye_native_diag/parameters/result")
    print("Capture a fresh kernel transcript for this single insertion before unloading.")


PASS = re.compile(
    r"HAWKEYE_CODEC_PAYLOAD_PASS input_bytes=(?P<input_bytes>\d+) output_bytes=(?P<output_bytes>\d+)"
    r" upload_ns=(?P<upload_ns>\d+) codec_ns=(?P<codec_ns>\d+) download_ns=(?P<download_ns>\d+)\b"
)
FINISH = re.compile(r"HAWKEYE_NATIVE_FINISH result=(?P<result>-?\d+) quarantined=(?P<quarantined>\d+)\b")


def classify_farm_payload(log: str, returncode: int | None, sof_sha256: str) -> str:
    """Determine whether the bench may restore SRAM after a fixed farm replay."""
    if returncode not in (0, 1) or any(marker in log for marker in
                                       ("HAWKEYE_PAYLOAD_RETAINED", "HAWKEYE_NATIVE_QUARANTINE")):
        return "payload_hold"
    expected = {"bdf": "0000:02:00.0", "sof_sha256": sof_sha256}
    safe = []
    exact = []
    lines = log.splitlines()
    for line_number, line in enumerate(lines):
        marker, _, data = line.partition(" ")
        if marker in ("HAWKEYE_FARM_PAYLOAD_SAFE", "HAWKEYE_FARM_PAYLOAD_PASS"):
            try:
                if json.loads(data) != expected:
                    return "payload_hold"
            except (ValueError, TypeError):
                return "payload_hold"
            if marker == "HAWKEYE_FARM_PAYLOAD_SAFE":
                safe.append(line_number)
            else:
                exact.append(line_number)
    if len(safe) != 1:
        return "payload_hold"
    if returncode == 1 and not exact:
        return "payload_fail_safe"
    if returncode == 0 and len(exact) == 1 and safe[0] < exact[0]:
        transcript = "\n".join(lines[:safe[0]])
        kernels = list(PASS.finditer(transcript))
        terminals = list(FINISH.finditer(transcript))
        if (len(kernels) == len(terminals) == 1 and terminals[0].groups() == ("0", "0")
                and kernels[0].end() < terminals[0].start()):
            measured = {name: int(value) for name, value in kernels[0].groupdict().items()}
            if (measured["input_bytes"], measured["output_bytes"]) == (FIXED_FARM_INPUT_BYTES, FIXED_FARM_OUTPUT_BYTES):
                if all(measured[field] > 0 for field in ("upload_ns", "codec_ns", "download_ns")):
                    return "payload_pass"
    return "payload_hold"


def receipt(stage_directory, transcript, output, sof_sha256=None):
    metadata = json.loads((stage_directory / "stage.json").read_text())
    frame = metadata["fixture"]
    matches(stage_directory / "fixture.prores", frame["input_bytes"], frame["input_sha256"])
    matches(stage_directory / "oracle.obu", frame["output_bytes"], frame["output_sha256"])
    if sha256(stage_directory / "hawkeye_native_diag.ko") != metadata["module_sha256"]:
        raise ValueError("staged diagnostic module changed")
    log = transcript.read_text()
    if sof_sha256 is not None and (re.fullmatch(r"[0-9a-f]{64}", sof_sha256) is None
                                  or classify_farm_payload(log, 0, sof_sha256) != "payload_pass"):
        raise ValueError("farm receipt lacks an exact, safely retired run for the selected SOF")
    passes = list(PASS.finditer(log))
    finishes = list(FINISH.finditer(log))
    if (len(passes) != 1 or len(finishes) != 1 or "HAWKEYE_NATIVE_QUARANTINE" in log
            or finishes[0].groups() != ("0", "0") or finishes[0].start() < passes[0].end()):
        raise ValueError("transcript lacks one exact successful, non-quarantined payload run")
    measured = {name: int(value) for name, value in passes[0].groupdict().items()}
    if measured["input_bytes"] != frame["input_bytes"] or measured["output_bytes"] != frame["output_bytes"]:
        raise ValueError("kernel receipt does not match the staged fixture/oracle lengths")
    if any(not measured[name] for name in ("upload_ns", "codec_ns", "download_ns")):
        raise ValueError("kernel receipt contains a missing stage interval")
    result = {
        "schema": 1,
        "status": "pass",
        "scope": "one unpaced physical DMA correctness smoke on a fresh single stream",
        "stage_boundaries": {
            "upload_ns": "H2C submission through fenced DDR completion and host ACK",
            "codec_ns": "codec descriptor staging through fenced completion and mailbox POP",
            "download_ns": "C2H submission through marker, exact AV1 and guard comparison, and output release",
        },
        "measured": measured,
        "upload_MB_s": measured["input_bytes"] * 1000 / measured["upload_ns"],
        "download_MB_s": measured["output_bytes"] * 1000 / measured["download_ns"],
        "total_service_ns": measured["upload_ns"] + measured["codec_ns"] + measured["download_ns"],
        "fixture": frame,
        "module_sha256": metadata["module_sha256"],
        "kernel_transcript_sha256": sha256(transcript),
        "paced_gate": {"status": "unmeasured", "rate_fps": 32, "release_interval_ms": 31.25,
                       "duration_s": 600, "picture_count": 19200},
    }
    if sof_sha256 is not None:
        result["sof_sha256"] = sof_sha256
    with output.open("x") as sink:
        sink.write(json.dumps(result, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("stage")
    prepare.add_argument("bundle", type=Path)
    prepare.add_argument("module", type=Path)
    prepare.add_argument("output", type=Path)
    inspect = commands.add_parser("receipt")
    inspect.add_argument("stage", type=Path)
    inspect.add_argument("transcript", type=Path)
    inspect.add_argument("output", type=Path)
    inspect.add_argument("--sof-sha256", help="require the full farm command receipt for this programmed image")
    args = parser.parse_args()
    if args.command == "stage":
        stage(args.bundle, args.module, args.output)
    else:
        receipt(args.stage, args.transcript, args.output, args.sof_sha256)


if __name__ == "__main__":
    main()
