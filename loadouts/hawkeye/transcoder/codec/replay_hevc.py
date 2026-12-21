#!/usr/bin/env python3
"""Replay the restricted donor HEVC route with a portable Arria 10 luma filter."""

import argparse
import csv
from hashlib import file_digest
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify_closed_gop(out, bench, manifest, receipt):
    uhd = bench.selected_bytes(bench.FIXTURE / "decoded.yuv", [bench.UHD_BYTES] * 12)
    hd = bench.selected_bytes(bench.AV1_ORACLE / "input.i420", [bench.HD_BYTES] * 12)
    av1 = json.loads((bench.AV1_ORACLE / "result.json").read_text())
    sizes = [row[1] for row in av1["frame_id_bytes_cycles_to_last_cycles_to_first"]]
    out_av1 = out / "camera.obu"
    if ((out / "published-ddr.yuv").read_bytes() != uhd or (out / "native-scaled.yuv").read_bytes() != hd
            or out_av1.read_bytes() != bench.selected_bytes(bench.AV1_ORACLE / "hardware.obu", sizes)):
        raise ValueError("Portable closed-GOP surface or AV1 data differs from the donor oracle")
    reconstruction = bench.selected_bytes(bench.AV1_ORACLE / "reconstruction.i420", [bench.HD_BYTES] * 12)
    fallback = bench.ROOT.parent / "pcie_dp_ddr_overlay_a5_es/capture/tools/ffmpeg"
    ffmpeg = os.environ.get("FFMPEG") or shutil.which("ffmpeg") or fallback
    decoders = {}
    for name in ("libdav1d", "libaom-av1"):
        decoded = out / f"{name}.i420"
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-f", "obu", "-c:v", name,
                        "-i", out_av1, "-pix_fmt", "yuv420p", "-f", "rawvideo", decoded], check=True)
        if decoded.read_bytes() != reconstruction:
            raise ValueError(f"{name} differs from the independent reconstruction for the selected GOP")
        decoders[name] = digest(decoded)
    receipt.update(camera_au=list(bench.SELECTED), source_sha256=manifest["sha256"]["input.hevc"],
                   matched_uhd_sha256=digest(out / "published-ddr.yuv"), matched_hd_sha256=digest(out / "native-scaled.yuv"),
                   av1_sha256=digest(out_av1), stock_av1_decoder_sha256=decoders)
    return receipt


def snapshot_first_gop(out, previous, bench):
    telemetry = previous / "picture-telemetry.tsv"
    with telemetry.open() as stream:
        rows = csv.DictReader(stream, delimiter="\t")
        first = [row for row in rows if int(row["au"]) < 6]
        expected = [(0, 95), (1, 95), (2, 34), (2, 112), (2, 95), (3, 95), (4, 95), (5, 95)]
        if [(int(row["au"]), int(row["status"])) for row in first] != expected:
            raise ValueError("The first six pictures and both ordered rejection tests are not yet complete")
        with (out / telemetry.name).open("w") as dest:
            writer = csv.DictWriter(dest, fieldnames=rows.fieldnames, delimiter="\t")
            writer.writeheader()
            writer.writerows(first)
    av1_bytes = sum(int(row["av1_bytes"]) for row in first if int(row["accepted"]))
    for name, count in (("published-ddr.yuv", 6 * bench.UHD_BYTES), ("native-scaled.yuv", 6 * bench.HD_BYTES),
                        ("camera.obu", av1_bytes)):
        with (previous / name).open("rb") as source:
            remaining = count
            with (out / name).open("wb") as dest:
                while remaining:
                    chunk = source.read(min(remaining, 1 << 20))
                    if not chunk:
                        raise ValueError(f"Still waiting for the complete first-GOP bytes in {previous / name}")
                    dest.write(chunk)
                    remaining -= len(chunk)
    return {"capture_scope": "First closed GOP prefix of the full portable replay", "rejected": 2,
            "expected_pictures": 6, "source_run": str(previous), "first_gop_av1_bytes": av1_bytes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--donor", type=Path, required=True)
    parser.add_argument("--gop", choices=("all", "first", "second"), default="all")
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--reuse-build", type=Path, help="Reuse the verified simulator from a previous replay directory")
    parser.add_argument("--snapshot-first", type=Path, help="Verify the first completed closed GOP from a full run")
    args = parser.parse_args()
    if args.snapshot_first and args.gop != "first":
        parser.error("--snapshot-first requires --gop first")
    donor, out = args.donor.resolve(), args.out.resolve()
    out.mkdir(parents=True)

    wide = donor / "work/hevc/heldout-fast-idr-wide-p-join"
    trial = runpy.run_path(str(wide / "replay.py"))
    bench = trial["joined"]
    bench.RTL, bench.SIM = wide / "rtl", wide / "sim"
    bench.SELECTED = {"all": trial["FULL"], "first": tuple(range(6)), "second": tuple(range(6, 12))}[args.gop]
    expected_sources = json.loads((wide / "source-manifest.json").read_text())
    if any(digest(wide / name) != value for name, value in expected_sources.items()):
        raise ValueError("The donor camera replay overlay differs from the archived sources")
    compile_rtl = bench.compile_rtl
    luma_pair = donor / "rtl/tensor/hevc_luma_pair.sv"
    dot = Path(__file__).resolve().with_name("hevc_luma_dot_arria10.sv")
    patched = out / luma_pair.name
    luma = luma_pair.read_text()
    head, scalar = luma.split("    end else begin : scalar_filter\n", maxsplit=1)
    _, tail = scalar.split("\n    end\n", maxsplit=1)
    patched.write_text(head + """    end else begin : scalar_filter
        assign backend_ready = 1;
        assign loading = 0;
        hevc_luma_dot_arria10 filter (
            .clk(clk), .phase(phase), .pixels(pixels), .dot_a(dot_a), .dot_b(dot_b)
        );
    end
""" + tail)

    def compile_portable(build, top, sources):
        selected = []
        for item in sources:
            if item == "-GRESIDENT_LUMA=1'b1":
                selected.append("-GRESIDENT_LUMA=1'b0")
            elif item == luma_pair:
                selected.extend((patched, dot))
            elif Path(item).name not in {"hevc_luma_resident.sv", "tensor_gate_model.sv"}:
                selected.append(item)
        receipt = {"sources_and_flags": list(map(str, selected)), "hashes": {
            str(path): digest(path) for path in selected if isinstance(path, Path)
        }}
        (out / "build-inputs.json").write_text(json.dumps(receipt, indent=2) + "\n")
        return compile_rtl(build, top, selected)

    bench.compile_rtl = compile_portable
    manifest = json.loads((bench.FIXTURE / "manifest.json").read_text())
    source = bench.FIXTURE / "input.hevc"
    if digest(source) != manifest["sha256"]["input.hevc"]:
        raise ValueError("Input differs from the archived restricted HEVC camera fixture")
    expect_reject = 0 if args.gop == "second" else 2
    trial["cases"](out, manifest, source.read_bytes(), bench.SELECTED, bool(expect_reject))
    if args.reuse_build or args.snapshot_first:
        previous = (args.reuse_build or args.snapshot_first).resolve()
        saved = json.loads((previous / "build-inputs.json").read_text())
        sources = saved["sources_and_flags"]
        if ("-GRESIDENT_LUMA=1'b0" not in sources or str(dot) not in sources
                or digest(patched) != digest(previous / patched.name)
                or any(digest(Path(path)) != value for path, value in saved["hashes"].items())):
            raise ValueError("The earlier build does not match the portable source hashes")
        binary = previous / "build/p_native_prediction_seam/Vp_native_prediction_seam"
        (out / "build-inputs.json").write_text(json.dumps(saved, indent=2) + "\n")
    else:
        binary = bench.compile_model(out / "build")
    if args.snapshot_first:
        model = snapshot_first_gop(out, args.snapshot_first.resolve(), bench)
    else:
        command = [binary, out / "jobs.txt", out / "blocks.txt", bench.IDRS,
                   bench.FIXTURE / "decoded.yuv", out / "reconstructed-p.yuv", out]
        (out / "command.json").write_text(json.dumps(list(map(str, command)), indent=2) + "\n")
        stdout = subprocess.check_output(command, text=True, timeout=args.timeout)
        (out / "trace.log").write_text(stdout)
        model = {key: int(value) for key, value in (item.split("=") for item in stdout.split())}
        if model["rejected"] != expect_reject or model["weight_load_clocks"] != 0:
            raise ValueError("Unexpected rejection count or native tensor weight loading on the portable path")
    report = out / "result.json"
    if args.gop == "all":
        bench.verify(out, manifest, model)
        receipt = json.loads(report.read_text())
    else:
        receipt = verify_closed_gop(out, bench, manifest, model)
    portable = bench.telemetry(out / "picture-telemetry.tsv")
    native = bench.telemetry(wide / "all-12/picture-telemetry.tsv")
    if any(portable[i]["luma_issues"] != native[i]["luma_issues"] or portable[i]["tensor_issues"]
           for i in bench.SELECTED):
        raise ValueError("The portable filter did not consume the same windows without the native tensor")
    receipt["horizontal_filter"] = "Arria 10 portable signed multiply and four-stage sum pipeline"
    receipt["simulator_sha256"] = digest(binary)
    receipt["per_picture"] = {i: {"portable_total_cycles": portable[i]["total_clocks"],
                                  "donor_total_cycles": native[i]["total_clocks"],
                                  "portable_luma_issues": portable[i]["luma_issues"],
                                  "donor_tensor_issues": native[i]["tensor_issues"]}
                              for i in bench.SELECTED}
    report.write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
