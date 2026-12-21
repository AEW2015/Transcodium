#!/usr/bin/env python3
"""Freeze a hardware PR playlist only after the matching routed artifacts pass."""

import argparse
from datetime import datetime, timezone
from hashlib import file_digest
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from farm_pr_playlist import CHECKS, MAX_INPUT_BYTES, MAX_INPUT_BYTES_1440, MAX_OUTPUT_BYTES, MAX_PARTIAL_BYTES, SEQUENCE


HERE = Path(__file__).resolve().parent
GUARD = HERE / "farm_bar0_smoke.py"
BAR_SOURCE = HERE.parents[1] / "hawkeye_bar_replay.c"
BAR_SOURCE_SHA256 = "de0a93e71d9dedb120a21396957950c8ddc3686993730b715bdc70b48d00ee00"
DEVICE = "10AX048E4F29E3SG"
SOF_REVISION = "hawkeye_prores_av1_fit"
REVISIONS = {1: "prores_av1_impl", 2: "hevc_av1_impl", 10: "hevc_av1_1440_impl"}
FIXTURES = {
    1: ("prores-av1-held-out-v2", "cae00625f9eb68437e00130172790e8510cf9816f1eb2789167db428c75b8713", "prores"),
    2: ("hevc-av1-1080p-eight-gop-v1", "1414878a0c88f211363d11a1a0c234c511a9653189f6a264aaec3a7c31d15881", "hevc"),
    10: ("hevc-av1-1440p-eight-gop-v1", "6dd7e3eb36b57e236e31cb5f388dea97f6f733a6f38b4deb8803f15fa470f243", "hevc"),
}
UTC_FORMAT = "%Y%m%d%H%M%SZ"

PR_DRAIN = r'''static void drain_pr(volatile uint32_t *bar)
{
    const uint32_t idle = UINT32_C(0x101);
    const uint32_t mask = UINT32_C(0x155);
    uint32_t control = transfer(bar, false, CSR_CONTROL, 0);
    require((control & UINT32_C(0x17f)) == UINT32_C(0x12), "PR controller is not active and out of isolation");
    uint64_t begin = now_ns();
    uint32_t state;
    do {
        state = transfer(bar, false, CSR_STREAM_STATE, 0);
        require(now_ns() - begin < poll_timeout_ns, "stream zero commands, completions or output lease did not drain");
    } while ((state & mask) != idle);
    printf("persona=%" PRIu32 " generation=%" PRIu32 " stream_state=%" PRIu32 " drained_ns=%" PRIu64 "\n",
           transfer(bar, false, CSR_PERSONA, 0), transfer(bar, false, CSR_GENERATION, 0), state, now_ns());
}

'''


def pin(path):
    with path.open("rb") as stream:
        require(bool(stream.read(1)), f"empty playlist artifact: {path}")
        stream.seek(0)
        return file_digest(stream, "sha256").hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def timing(report):
    summary = report.read_text()
    checks = {}
    for name in CHECKS:
        values = re.findall(rf"^Type\s+: {name} '[^']+'\nSlack\s+: (-?\d+\.\d+)", summary, re.M)
        require(values and min(map(float, values)) >= 0, f"{report.name} misses routed {name}")
        checks[name] = min(map(float, values))
    return {"summary_sha256": pin(report), "slack_ns": checks}


def project_identity(project, revision):
    preparation = json.loads((project / "preparation.json").read_text())
    base_id = preparation["expected_base_id"]
    require(preparation["project"] == SOF_REVISION and preparation["device"] == DEVICE and
            re.fullmatch(r"[0-9a-f]{64}", base_id), "unexpected common PR project identity")
    qsf = project / f"{revision}.qsf"
    require(pin(qsf) == preparation["revisions"][revision]["qsf_sha256"], f"unsealed {revision} QSF")
    if revision == REVISIONS[10]:
        geometry = preparation["geometry_1440"]
        require((geometry["revision"], geometry["persona_id"]) == (revision, 10),
                "the 1440p prepared revision does not bind persona 10")
    return base_id


def assembly_report(directory, revision, require_masks):
    fitter = (directory / f"{revision}.fit.summary").read_text()
    require("Successful" in fitter and DEVICE in fitter, f"no successful HawkEye fit for {revision}")
    report = directory / f"{revision}.asm.rpt"
    text = report.read_text()
    ids = re.findall(r"^Info \(14757\): The PR bitstream ID is (0x[0-9a-fA-F]+)$", text, re.M)
    require(len(ids) == 1 and "Quartus Prime Assembler was successful" in text, "no successful assembly and PR ID")
    if require_masks:
        require(f"Using revision output_files/{SOF_REVISION}.codec_partition.pmsf as a baseline" in text and
                f"Using revision output_files/{SOF_REVISION}.static.msf as a baseline for static mask verification" in text and
                f"Using revision output_files/{SOF_REVISION}.sof as a baseline for root region logic preservation verification" in text,
                "the assembler did not confirm the matching static image and partition masks")
    return {"bitstream_id": ids[0].lower(), "report_sha256": pin(report)}


def artifacts(base, builds):
    location = base / "output_files"
    base_id = project_identity(base, SOF_REVISION)
    require(f"BASE_ID = 256'h{base_id}" in (base / f"{SOF_REVISION}.sv").read_text(), "static base identity changed")
    sof = location / f"{SOF_REVISION}.sof"
    sof_sha = pin(sof)
    qdb_sha = pin(base / "pr_static.qdb")
    base_asm = assembly_report(location, SOF_REVISION, False)
    base_timing = timing(location / f"{SOF_REVISION}.sta.summary")
    expected_masks = {f"{SOF_REVISION}.{suffix}": pin(location / f"{SOF_REVISION}.{suffix}")
                      for suffix in ("codec_partition.pmsf", "static.msf")}
    partials = {}
    for persona, build in builds.items():
        revision = REVISIONS[persona]
        require(project_identity(build, revision) == base_id, f"persona {persona} is from a different static base")
        require(pin(build / "pr_static.qdb") == qdb_sha, f"persona {persona} imported the wrong static QDB")
        output = build / "output_files"
        require(pin(output / sof.name) == sof_sha, f"persona {persona} imported the wrong baseline SOF")
        require(all(pin(output / filename) == sha for filename, sha in expected_masks.items()),
                f"persona {persona} does not contain the matched baseline masks")
        report = assembly_report(output, revision, True)
        require(report["bitstream_id"] == base_asm["bitstream_id"], f"persona {persona} compiled a different PR ID")
        partial = output / f"{revision}.codec_partition.rbf"
        require(partial.is_file() and 0 < partial.stat().st_size <= MAX_PARTIAL_BYTES,
                f"persona {persona} missing a complete RBF")
        partials[persona] = {"partial": partial, "partial_sha256": pin(partial),
                             "timing": timing(output / f"{revision}.sta.summary"), "assembly": report}
    return {"base_id": base_id, "sof_sha256": sof_sha, "qdb_sha256": qdb_sha, "baseline_masks": expected_masks,
            "timing": base_timing, "assembly": base_asm}, partials


def copy_asset(path, output, name=None, expected=None):
    name = name or path.name
    destination = output / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, destination)
    actual = pin(destination)
    require(expected is None or actual == expected, f"asset changed while staging {name}")
    return {"path": name, "sha256": actual}


def frames(persona, fixture_root, output):
    directory, expected, suffix = FIXTURES[persona]
    source = fixture_root / directory
    manifest = source / "manifest.json"
    require(pin(manifest) == expected, "fixture manifest drift")
    fixture = json.loads(manifest.read_text())
    size = [2560, 1440] if persona == 10 else [1920, 1080]
    require((fixture.get("persona_id", 1), fixture.get("output_size", [1920, 1080])) == (persona, size),
            "fixture persona or geometry changed")
    rows = fixture["frames"][:6]
    data = []
    for index, row in enumerate(rows):
        packet = source / f"{'input' if persona >= 5 else 'frame'}-{index}.{suffix}"
        oracle = source / f"{'expected' if persona >= 5 else 'frame'}-{index}.obu"
        keys = (row.get("random_access", index == 0), row.get("keyframe", index % 3 == 0))
        refs = {}
        limit = MAX_INPUT_BYTES_1440 if persona == 10 else MAX_INPUT_BYTES
        for kind, path, maximum in (("input", packet, limit), ("output", oracle, MAX_OUTPUT_BYTES)):
            require(0 < path.stat().st_size == row[kind + "_bytes"] <= maximum, "closed-group fixture size changed")
            refs[kind] = copy_asset(path, output, f"fixtures/{persona}/{path.name}", expected=row[kind + "_sha256"])
        data.append({**refs, "pts": row["pts"], "dts": row.get("dts", row["pts"]), "random_access": keys[0], "keyframe": keys[1]})
    require(len(data) == 6 and data[0]["random_access"], "the fixture does not have the required restart")
    return data


def build_host(output):
    require(pin(BAR_SOURCE) == BAR_SOURCE_SHA256, "the checked BAR utility source changed")
    source = output / "hawkeye_pr_bar_replay.c"
    code = BAR_SOURCE.read_text()
    entry = "int main(int argc, char **argv)\n{\n"
    require(code.count(entry) == 1, "the BAR utility entry point changed")
    commands = '''    if (argc == 3 && !strcmp(argv[2], "drain-pr")) {
        drain_pr(open_bar(argv[1]));
        return 0;
    }
'''
    source.write_text(code.replace(entry, PR_DRAIN + entry + commands))
    binary = output / "hawkeye-pr-bar-replay"
    subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", binary, source], check=True)
    return {"path": binary.name, "sha256": pin(binary)}


def package(static, partials, fixture_root, output, expiry):
    metadata = {"schema": 1, "interface_version": 1, **static,
                "routed_base_timing_pass": True, "routed_persona_timing_pass": True,
                "guard": copy_asset(GUARD, output), "host_binary": build_host(output),
                "segments": []}
    copy_asset(HERE / "farm_pr_playlist.py", output)
    prepared = {persona: frames(persona, fixture_root, output) for persona in REVISIONS}
    partial_refs = {persona: copy_asset(row["partial"], output, expected=row["partial_sha256"])
                    for persona, row in partials.items()}
    metadata["persona_provenance"] = {
        persona: {key: value for key, value in row.items() if key != "partial"}
        for persona, row in partials.items()
    }
    for index, (persona, height) in enumerate(SEQUENCE):
        metadata["segments"].append({"persona": persona, "height": height, "frames": prepared[persona],
                                     "partial": partial_refs[persona] if index else None})
    (output / "plan.json").write_text(json.dumps(metadata, indent=2) + "\n")
    files = {str(path.relative_to(output)): pin(path) for path in sorted(output.rglob("*")) if path.is_file()}
    template = (HERE / "install_farm_pr_playlist.py.in").read_text()
    require(template.count("@@FILES@@") == template.count("@@DEADLINE@@") == 1,
            "unexpected fixed PR installer template")
    installer = template.replace("@@FILES@@", repr(files)).replace("@@DEADLINE@@", repr(expiry))
    compile(installer, "install_farm_pr_playlist.py", "exec")
    (output / "install_farm_pr_playlist.py").write_text(installer)


def stage(base, builds, fixture_root, output, expiry):
    deadline = datetime.strptime(expiry, UTC_FORMAT).replace(tzinfo=timezone.utc)
    require(deadline.strftime(UTC_FORMAT) == expiry and datetime.now(timezone.utc) < deadline,
            "expiry must be a future UTC timestamp in YYYYMMDDHHMMSSZ format")
    static, partials = artifacts(base, builds)
    require(not output.exists() and not output.is_symlink(), "use a fresh playlist staging directory")
    with TemporaryDirectory(prefix=".hawkeye-pr-playlist-", dir=output.parent) as scratch:
        staged = Path(scratch)
        package(static, partials, fixture_root, staged, expiry)
        staged.rename(output)
    return {name: pin(output / name) for name in ("plan.json", "install_farm_pr_playlist.py")}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for label in ("base", "prores_impl", "hevc_impl", "hevc_1440_impl", "fixture_root", "output"):
        cli.add_argument(label, type=Path)
    cli.add_argument("--expiry", required=True, help="reviewed UTC grant cutoff in YYYYMMDDHHMMSSZ format")
    opts = cli.parse_args()
    try:
        builds = {1: opts.prores_impl, 2: opts.hevc_impl, 10: opts.hevc_1440_impl}
        print(json.dumps(stage(opts.base, builds, opts.fixture_root, opts.output, opts.expiry), indent=2))
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        cli.exit(1, f"{cli.prog}: {error}\n")
