#!/usr/bin/env python3
"""Measure original AU0 VCL services with the already linked first-level native model."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shlex
from shutil import disk_usage
import subprocess


HERE = Path(__file__).resolve().parent
RTL = HERE / "sony-au0-chroma-first-level-vcl4.json"
NATIVE = HERE.parent / "sony-native-i-picture-reproduction.json"
COMMANDS = HERE.parent / "context_handoff/sony-au0-context-handoff.json"
PINS = {
    RTL: "ccba4b6fe69b0d384a6f96023ed8bd67edb03ec1358656fbe13c3a71ac1d938d",
    NATIVE: "da943afa7560f353a44081c0ab944331e98a61d9e5077da1727c0e65f43a9739",
    COMMANDS: "e78266a556d5ef0431978909268f83b8a31cddc12df65ab8aee361353858ad3a",
}
GAP = 3
CLOCK = 125_000_000
Y_BYTES = 3840 * 2160
UV_BYTES = Y_BYTES // 4
MB_PER_ROW = 240
ROW_BYTES = 3840 * 16


def digest(path):
    with path.open("rb") as stream:
        result = sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def require(ok, description):
    if not ok:
        raise ValueError(description)


def linked_model(root, expected):
    model = root / "obj/Vsony_native_row_pixels_tb"
    manifest = Path(f"{model}__verFiles.dat")
    invocation = next(line for line in manifest.read_text().splitlines() if line.startswith("C "))
    arguments = shlex.split(shlex.split(invocation)[1])
    inputs = [Path(value) for value in arguments if value.endswith((".sv", ".cpp"))]
    lint = [Path(value) for value in arguments if value.endswith("/lint.vlt")]
    require(len(inputs) == len(expected) and {p.name: digest(p) for p in inputs} == expected and
            len(lint) == 1 and digest(lint[0]) == "e41e5e01091680be50440106bc6d40a6eaa53610c32112d209d8e944d37b3245" and
            (root / "linked").is_file() and model.is_file(), "linked source or lint manifest differs from the exact retime")
    return model, digest(manifest), {path.name: path for path in inputs}


def plane_spans(first, count):
    require(first % MB_PER_ROW == count % MB_PER_ROW == 0, "original slice must fill contiguous UHD rows")
    y = first // MB_PER_ROW * ROW_BYTES
    length = count // MB_PER_ROW * ROW_BYTES
    return ((y, length), (Y_BYTES + y // 4, length // 4), (Y_BYTES + UV_BYTES + y // 4, length // 4))


def replay(model, output, vectors, stock, assembly, vcl, expected, profile):
    work = output / f"vcl-{vcl}"
    work.mkdir(mode=0o700)
    first, count = expected["first_mb"], expected["macroblocks"]
    log, pixels = work / "model.log", work / "private-strip.i420"
    with log.open("xb") as stream:
        run = subprocess.run([model, vectors, str(GAP), pixels, str(first)], cwd=work,
                             stdout=stream, stderr=subprocess.STDOUT, timeout=350)
    lines = log.read_text().splitlines()
    require(run.returncode == 0 and bool(lines), f"original VCL{vcl} replay failed: {' | '.join(lines[-5:])}")
    observed_first, observed_count, size, cycles = map(int, lines[-1].split())
    require((observed_first, observed_count, size) == (first, count, count * 384), "native slice coverage differs")
    spans = plane_spans(first, count)
    payload = pixels.read_bytes()
    require(payload == b"".join(stock[offset:offset + length] for offset, length in spans), "independent UHD strip differs")
    source = 0
    for offset, length in spans:
        assembly[offset:offset + length] = payload[source:source + length]
        source += length
    timing = list(map(int, (work / "window-monitor.log").read_text().split()))
    arithmetic = profile["arithmetic_commands"]
    require(len(timing) == 8 and timing[:3] == [arithmetic[name] for name in ("decision", "bypass", "terminate")] and
            timing[-1] == expected["ending_cabac_bits"], "original logical bin counts or consumed bits differ")
    early = list(map(int, (work / "chroma-first-level.log").read_text().split()))
    require(len(early) == 4 and all(count > 0 for count in early[:2]), "retimed chroma owners were not exercised")
    pair_issue, pair_commit = map(int, (work / "i16-pair.log").read_text().split())
    require(pair_issue == pair_commit, "original slice left an I16 pair outstanding")
    return {"vcl": vcl, "first_mb": first, "last_mb": expected["actual_end_mb"], "macroblocks": count,
            "service_cycles_through_last_pixels": cycles, "slices_per_second_at_assumed_125_mhz": CLOCK / cycles,
            "stock_i420_bytes": size, "stock_i420_strip_sha256": digest(pixels), "compressed_rbsp_sha256": expected["rbsp_sha256"],
            "positive_terminate": [expected[key] for key in ("actual_end_mb", "ending_cabac_bits", "ending_range", "ending_offset",
                                                              "picked_source_terminate_bin")],
            "logical_commands": {name: value for name, value in zip(("decision", "bypass", "terminate"), timing[:3], strict=True)},
            "i16_normalized_pairs": pair_issue,
            "early_chroma_dc_ac_fallback_inferred": early, "model_log_sha256": digest(log)}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "linked", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--vcl", nargs="+", type=int, choices=range(1, 9), default=list(range(1, 9)))
    args = parser.parse_args()
    require(len(args.vcl) == len(set(args.vcl)), "duplicate slice selection")
    require(all(digest(path) == expected for path, expected in PINS.items()), "reference controls changed")
    rtl, native, commands = [json.loads(path.read_text()) for path in PINS]
    vectors = args.native / "private-picture-vectors.txt"
    stock_path = args.oracle / "stock.i420"
    require(digest(vectors) == rtl["source_vectors_sha256"] == commands["native_vectors_sha256"] and
            digest(args.native / NATIVE.name) == PINS[NATIVE] == commands["fresh_native_proof_sha256"] and
            digest(stock_path) == native["stock_i420_sha256"], "original compressed vectors or independent stock image changed")
    memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:")))
    free = disk_usage(args.output.parent).free
    require(memory >= 12 * 1024**2 and free >= 8 * 1024**3 + 64 * 1024**2, "sequential native replay needs resource headroom")
    model, compiled, _ = linked_model(args.linked, rtl["source_sha256"])
    inventory = native["native_slice_boundaries"]
    require(len(inventory) == 8 and sum(row["macroblocks"] for row in inventory) == 32400 and
            all(a["actual_end_mb"] + 1 == b["first_mb"] for a, b in zip(inventory, inventory[1:])), "sealed AU0 geometry differs")
    profiles = next(row["profile_by_vcl"] for row in commands["observations"] if row["gap_cycles"] == GAP)
    stock = stock_path.read_bytes()
    assembly = bytearray(len(stock))
    args.output.mkdir(mode=0o700)
    results = []
    for vcl in args.vcl:
        expected, profile = inventory[vcl - 1], profiles[vcl - 1]
        require(expected["first_mb"] == profile["first_mb"], "native source profile addresses differ")
        result = replay(model, args.output, vectors, stock, assembly, vcl, expected, profile)
        if vcl == 4:
            require(result["service_cycles_through_last_pixels"] == rtl["slice_cycles"] and
                    result["stock_i420_strip_sha256"] == rtl["stock_i420_sha256"], "VCL4 fails to reproduce the sealed first-level result")
        results.append(result)
        print(f"VCL{vcl} exact, {result['service_cycles_through_last_pixels']:,} clocks", flush=True)
    full = len(results) == 8
    assembly_hash = sha256(assembly).hexdigest() if full else None
    require(not full or assembly_hash == native["stock_i420_sha256"], "reassembled AU0 surface differs from independent stock")
    result = {"schema": "hawkeye-sony-au0-first-level-slice-service-v1", "physical": False,
              "scope": "independent compressed-RBSP slice starts through one reused linked RTL binary and host planar reassembly",
              "fresh_model_process_per_slice": True, "live_annexb_ingress_or_ddr_fence": False,
              "clock_hz_assumed": CLOCK, "ready_valid_gap": GAP, "retime_receipt_sha256": PINS[RTL],
              "native_vectors_sha256": digest(vectors), "native_picture_control_sha256": PINS[NATIVE],
              "arithmetic_control_sha256": PINS[COMMANDS], "linked_source_manifest_sha256": compiled, "model_sha256": digest(model),
              "host_reassembled_full_i420_sha256": assembly_hash, "slice_service": sorted(results, key=lambda row: row["vcl"]),
              "sum_independent_slice_service_cycles": sum(row["service_cycles_through_last_pixels"] for row in results)}
    if full:
        worst = max(results, key=lambda row: row["service_cycles_through_last_pixels"])
        result["slowest_slice_service"] = {"vcl": worst["vcl"], "cycles": worst["service_cycles_through_last_pixels"],
                                            "slices_per_second_at_assumed_125_mhz": worst["slices_per_second_at_assumed_125_mhz"]}
    (args.output / "sony-au0-first-level-slice-service.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
