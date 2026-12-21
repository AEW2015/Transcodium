#!/usr/bin/env python3
"""Create a staged fixed-profile installer bound to a real timing-passed SOF."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from farm_duplex_capture import FIRMWARE_SHA256, KERNEL_RELEASE, MODULE_BUILD_ID, MODULE_SHA256


FILES = {
    "farm_duplex_capture.py": HERE,
    "farm_bar0_smoke.py": HERE.parents[2],
    "farm_payload_smoke.py": HERE.parents[1],
    "farm_paced_capture.py": HERE.parents[1],
}


def file_digest(path):
    result = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def generate(sof, timing, output):
    if sof.suffix.lower() != ".sof" or sof.stat().st_size == 0:
        raise ValueError("expected the actual fitted .sof artifact")
    actual_sof = file_digest(sof)
    if not 0 < timing.stat().st_size <= 1024 * 1024:
        raise ValueError("invalid routed timing attestation extent")
    timing = timing.read_bytes()
    attestation = json.loads(timing)
    if attestation["routed_timing_pass"] is not True or attestation["sof_sha256"] != actual_sof:
        raise ValueError("reviewed routed timing attestation must match this exact SOF")
    permit = {
        "kernel_release": KERNEL_RELEASE, "module_sha256": MODULE_SHA256,
        "module_build_id": MODULE_BUILD_ID, "firmware_sha256": FIRMWARE_SHA256,
        "sof_sha256": actual_sof, "routed_timing_pass": True,
        "routed_timing_receipt_sha256": sha256(timing).hexdigest(),
    }
    bundle = {name: (source / name).read_bytes() for name, source in FILES.items()}
    bundle["build.json"] = (json.dumps(permit, sort_keys=True) + "\n").encode()
    bundle["timing-receipt.json"] = timing
    digests = {name: sha256(data).hexdigest() for name, data in bundle.items()}
    digests.update({"prores-av1-6.hwp": FIRMWARE_SHA256, "hawkeye_native_diag.ko": MODULE_SHA256})
    template = (HERE / "install_farm_duplex.py.in").read_text()
    if template.count("@@DIGESTS@@") != 1 or template.count("@@PERMIT@@") != 1:
        raise ValueError("unexpected fixed installer template")
    script = template.replace("@@DIGESTS@@", repr(digests)).replace("@@PERMIT@@", repr(permit))
    output.mkdir(parents=True)
    for name, data in bundle.items():
        (output / name).write_bytes(data)
    (output / "install_farm_duplex.py").write_text(script)
    return {**permit, "installer_sha256": sha256(script.encode()).hexdigest(), "files_sha256": digests}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sof", type=Path)
    parser.add_argument("timing_receipt", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(generate(args.sof, args.timing_receipt, args.output), indent=2))
    except (KeyError, OSError, ValueError) as error:
        parser.error(str(error))
