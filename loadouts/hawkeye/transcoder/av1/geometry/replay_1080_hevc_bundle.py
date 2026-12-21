#!/usr/bin/env python3
"""Replay a verified extended HEVC bundle on the original 1080p RTL lane."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from replay_av1_1440 import FFMPEG, REPO, digest, edit
from replay_hevc_geometry import bundled_oracle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True)
    cases, expected, reference, count = bundled_oracle(out, args.manifest.resolve(), "1080p")
    baseline = REPO / "build/hawkeye-integration/hevc-lane-full-synthetic/result.json"
    pinned = json.loads(baseline.read_text())
    command = pinned["build"].copy()
    bench_sv, template = map(Path, command[-2:])
    harness = {str(bench_sv), str(template)}
    terms = pinned["local_sources"]
    for source, sha in terms.items():
        if source not in harness and digest(Path(source)) != sha:
            raise ValueError(f"Pinned 1080p lane source changed: {source}")
    command[command.index("--Mdir") + 1] = str(out / "obj")
    staged_top = out / bench_sv.name
    staged_top.write_bytes(bench_sv.read_bytes())
    command[-2] = str(staged_top)
    bench = out / template.name
    bench.write_text(edit(template.read_text(),
                          'frames.size() == 6 || frames.size() == 15, "expected a six- or fifteen-picture HEVC replay"',
                          f'frames.size() == {count}, "extended HEVC fixture accounting changed"'))
    command[-1] = str(bench)
    tool = Path(command[0])
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (out / "build.log").open("w") as log:
        subprocess.run(command, env=env, check=True, stdout=log, stderr=subprocess.STDOUT)

    capture = out / "capture.obu"
    invocation = [str(out / "obj/Vprores_lane_sim"), str(cases), str(expected), str(capture)]
    with (out / "replay.log").open("w") as log:
        subprocess.run(invocation, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=1200)
    if digest(capture) != digest(expected):
        raise ValueError("The 1080p lane differs from the independent AV1 golden")
    decoders = {}
    for name, expected_recon in reference["decoders"].items():
        path = out / f"{name}.i420"
        subprocess.run([str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-f", "obu", "-c:v", name,
                        "-i", str(capture), "-pix_fmt", "yuv420p", "-f", "rawvideo", str(path)], check=True)
        decoders[name] = digest(path)
        if decoders[name] != expected_recon:
            raise ValueError(f"The 1080p lane reconstruction changed for {name}")
    receipt = {"scope": "Restricted HEVC compressed input to 1080p AV1 on original fenced RTL",
               "pictures": count, "codec_mhz": pinned["codec_mhz"], "memory_mhz": pinned["memory_mhz"],
               "timing": pinned["timing"], "input_bundle_sha256": digest(args.manifest),
               "capture_sha256": digest(capture), "stock_decoders": decoders, "build": command,
               "replay": invocation, "test_harness": {str(path): digest(path) for path in (staged_top, bench)},
               "baseline_sha256": digest(baseline)}
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(out / "result.json", flush=True)


if __name__ == "__main__":
    main()
