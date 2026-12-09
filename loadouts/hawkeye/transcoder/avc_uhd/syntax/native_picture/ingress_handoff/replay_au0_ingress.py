#!/usr/bin/env python3
"""Replay the actual first Sony IDR VCL from Annex B through the pinned AU0 decoder."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage_au0_ingress import TOP, decoder, driver


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[2]
ORACLE = AVC / "reference/sony-first-i-picture.json"
NATIVE = HERE.parent / "sony-native-i-picture-reproduction.json"
CANDIDATE = HERE.parent / "context_handoff/sony-au0-context-handoff.json"
INGRESS = AVC / "ingress"
RESULT = "sony-au0-first-vcl-live-ingress.json"
RP = "sony_native_row_pixels_tb"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def source_path(name, expected, *archives):
    paths = [*(folder / name for folder in archives), *AVC.rglob(name)]
    for path in paths:
        if path.is_file() and digest(path) == expected:
            return path.resolve()
    raise ValueError(f"could not find sealed source {name}")


def packet(args, oracle, vcl):
    compressed = args.oracle / "au0.h264"
    data = compressed.read_bytes()
    require(sha256(data).hexdigest() == oracle["annexb_sha256"], "original packed AU0 changed")
    starts = [(m.start(), m.end(), data[m.end()] & 31) for m in re.finditer(rb"\x00\x00(?:\x00)?\x01", data)]
    idrs = [(index, start, header) for index, (start, header, nal) in enumerate(starts) if nal == 5]
    require(len(idrs) == 8, "expected eight original IDR VCL NALs")
    index, first_start, nal_header = idrs[0]
    next_start = idrs[1][1]
    rbsp = data[nal_header + 1:next_start].replace(b"\x00\x00\x03", b"\x00\x00")
    require(len(rbsp) == vcl["rbsp_bytes"] and sha256(rbsp).hexdigest() == vcl["rbsp_sha256"],
            "complete first VCL does not match the sealed RBSP")
    bits = "".join(f"{byte:08b}" for byte in rbsp[:8])
    fields = []
    for _ in range(3):
        zeros = bits.index("1")
        fields.append(int(bits[zeros:2 * zeros + 1], 2) - 1)
        bits = bits[2 * zeros + 1:]
    require(fields[0] == 0 and fields[1] in (2, 7) and fields[2] in (2, 3), "unexpected original IDR header")
    tests = {"complete": data[:next_start], "truncated-payload": data[:nal_header + 1 + 1024]}
    tests["missing-pps"] = b"".join(data[start:starts[i + 1][0]] for i, (start, _, nal) in enumerate(starts[:index])
                                   if nal != 8) + data[first_start:next_start]
    return tests, {"nal_start_code_offset": first_start, "nal_header_offset": nal_header, "nal_end_offset": next_start,
                   "first_rbsp_offset": nal_header + 1, "pps_id": fields[2], "slice_type": fields[1],
                   "vcl_rbsp_sha256": vcl["rbsp_sha256"], "au0_annexb_sha256": oracle["annexb_sha256"]}


def compile_model(args, sealed):
    source_map = {}
    for name, expected in sealed["compiled_rtl_sha256"].items():
        if name in ("au0_cycle_profile.sv", "au0_context_handoff_profile.sv"):
            continue
        original = source_path(name, expected, args.native, args.context, args.bypass)
        if name in (f"{RP}.sv", f"{RP}.cpp"):
            is_rtl = name.endswith(".sv")
            path = args.output / (name if is_rtl else f"{TOP}.cpp")
            path.write_text((decoder if is_rtl else driver)(original.read_text()))
            source_map[path.name] = path
        else:
            source_map[name] = original
    for path in (HERE / f"{TOP}.sv", *(INGRESS / name for name in ("avc_annexb_rbsp.sv", "avc_header_prefix.sv", "ingress_tb.sv"))):
        source_map[path.name] = path
    helper = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helper["resolve_tool"](args.verilator)
    options = [verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
               "--Mdir", args.output / "obj", "--top-module", TOP, f"-I{AVC / 'cabac'}",
               args.native / "lint.vlt", *source_map.values()]
    with (args.output / "rtl-build.log").open("xb") as log:
        subprocess.run(options, stdout=log, stderr=subprocess.STDOUT, env=helper["verilator_environment"](verilator),
                       check=True, timeout=240)
    return args.output / "obj" / f"V{TOP}", {name: digest(path) for name, path in source_map.items()}


def replay(args, model, vectors, label, gap, data, pps, expected_strip):
    out = args.output / f"{label}-gap-{gap}"
    out.mkdir(mode=0o700)
    compressed, pic, path = out / "private.au0.h264", out / "private-strip.i420", out / "model.log"
    compressed.write_bytes(data)
    with path.open("xb") as log:
        process = subprocess.run([model, vectors, str(gap), pic, compressed, str(pps), label], stdout=log,
                                 stderr=subprocess.STDOUT, cwd=out, timeout=300)
    lines = path.read_text().splitlines()
    require(process.returncode == 0, lines[-1] if lines else "native first-VCL model returned an error")
    result = {"scenario": label, "gap_cycles": gap, "compressed_input_bytes": len(data),
              "compressed_input_sha256": digest(compressed), "model_log_sha256": digest(path)}
    if label == "complete":
        _, cabac, qp, selected_pps, header_cycles = lines[0].split()
        _, ar_range, offset = lines[1].split()
        _, cycles, macroblocks, samples = lines[2].split()
        require((int(cabac), int(qp), int(selected_pps), int(ar_range), int(offset)) == (5, 17, pps, 510, 503) and
                int(macroblocks) == 3840 and int(samples) == len(expected_strip) and pic.read_bytes() == expected_strip,
                "first live IDR VCL differs from its independent stock strip or source state")
        result.update(cabac_start_byte=int(cabac), slice_qp_y=int(qp), cabac_initial_offset=int(offset),
                      header_accepted_cycle=int(header_cycles), cycles_through_last_pixels=int(cycles),
                      macroblocks=int(macroblocks), stock_i420_strip_sha256=digest(pic))
    else:
        _, status, accepted, provisional = lines[-1].split()
        require((int(status), int(accepted)) == ((4, 0) if label == "missing-pps" else (1, 1)) and not pic.exists(),
                "failed input was admitted or published a picture incorrectly")
        result.update(error_status=int(status), accepted_vcl_headers=int(accepted), provisional_pixel_blocks=int(provisional))
    print(out.name, result.get("cycles_through_last_pixels", result.get("error_status")), flush=True)
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "context", "bypass", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    oracle, native, sealed = (json.loads(path.read_text()) for path in (ORACLE, NATIVE, CANDIDATE))
    require(digest(args.native / NATIVE.name) == digest(NATIVE) == sealed["fresh_native_proof_sha256"] and
            digest(args.context / CANDIDATE.name) == digest(CANDIDATE), "native AU0 or context handoff proof differs")
    vectors = args.native / "private-picture-vectors.txt"
    require(digest(vectors) == sealed["native_vectors_sha256"], "sealed original AU0 vectors differ")
    stock = (args.oracle / "stock.i420").read_bytes()
    require(len(stock) == oracle["stock_and_instrumented_i420_bytes"] and
            sha256(stock).hexdigest() == oracle["stock_and_instrumented_i420_sha256"], "independent full stock AU0 changed")
    full_y, strip_y = 3840 * 2160, 3840 * 256
    cb, cr = full_y, full_y + full_y // 4
    strip = stock[:strip_y] + stock[cb:cb + strip_y // 4] + stock[cr:cr + strip_y // 4]
    vcl = native["native_slice_boundaries"][0]
    tests, info = packet(args, oracle, vcl)
    args.output.mkdir(mode=0o700)
    model, compiled = compile_model(args, sealed)
    result = {"schema": "hawkeye-sony-au0-live-ingress-first-vcl-v1", "native_access_unit": 0, "original_vcl": 1,
              "physical": False, "pinned_context_handoff_sha256": digest(CANDIDATE), "source": info,
              "original_positive_terminate": [vcl[key] for key in ("actual_end_mb", "ending_cabac_bits",
                                                                  "ending_range", "ending_offset", "picked_source_terminate_bin")],
              "fixture_supplies": ["quantization_matrices", "chroma_qp_offsets"],
              "source_sha256": compiled, "observations": []}
    for label, gap in (("complete", 0), ("complete", 3), ("missing-pps", 0), ("truncated-payload", 0)):
        observation = replay(args, model, vectors, label, gap, tests[label], info["pps_id"], strip)
        if label == "complete":
            observation["original_packet_cabac_byte_offset"] = info["first_rbsp_offset"] + observation["cabac_start_byte"]
        result["observations"].append(observation)
        (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
