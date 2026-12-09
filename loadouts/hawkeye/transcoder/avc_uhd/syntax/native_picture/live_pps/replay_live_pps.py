#!/usr/bin/env python3
"""Connect the original Sony PPS matrices and chroma offsets to native VCL1."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess
import sys


HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "ingress_handoff"
sys.path.insert(0, str(OLD))
from replay_au0_ingress import AVC, CANDIDATE, INGRESS, NATIVE, ORACLE, RP, digest, packet, require, source_path
from stage_au0_ingress import decoder
from stage_live_pps import TOP, driver, framer_wrapper, prefix, top


SCALING = AVC / "scaling"
SCALE_RECEIPT = SCALING / "result.json"
LIVE_RECEIPT = OLD / "sony-au0-first-vcl-live-ingress.json"
RESULT = "sony-au0-first-vcl-live-pps.json"
START_CODE = re.compile(rb"\x00\x00(?:\x00)?\x01")
ESCAPED = re.compile(rb"\x00\x00\x03(?=[\x00-\x03])")


def signed_offset(bits, index):
    tail = bits[index:]
    zeros = tail.index("1")
    code = int(tail[zeros:2 * zeros + 1], 2) - 1
    value = (code + 1) // 2 if code & 1 else -(code // 2)
    return value, index + 2 * zeros + 1


def source_pps(tests):
    known = json.loads(SCALE_RECEIPT.read_text())["pps"]
    data = tests["complete"]
    starts = list(START_CODE.finditer(data))
    info = {}
    for index, nal in enumerate(starts[:-1]):
        if data[nal.end()] & 31 != 8:
            continue
        pps_id = 2 + len(info)
        reference = known[str(pps_id)]
        begin, end = nal.end() + 1, starts[index + 1].start()
        rbsp = ESCAPED.sub(b"\x00\x00", data[begin:end])
        require(sha256(rbsp).hexdigest() == reference["rbsp_sha256"], f"original PPS {pps_id} changed")
        bits = "".join(f"{byte:08b}" for byte in rbsp)
        first_bit = {2: 14, 3: 16}[pps_id]
        end_bit = reference["start_rbsp_bit"] + reference["consumed_scaling_bits"]
        cb, after_cb = signed_offset(bits, first_bit)
        cr, stop_bit = signed_offset(bits, end_bit)
        require((cb, cr) == (1, 1) and bits[after_cb:reference["start_rbsp_bit"]] == "10011" and
                bits[stop_bit] == "1" and set(bits[stop_bit + 1:]) <= {"0"}, f"original PPS {pps_id} fields changed")
        info[pps_id] = {**reference, "first_chroma_qp_offset_rbsp_bit": first_bit, "cb_offset": cb,
                        "second_chroma_qp_offset_rbsp_bit": end_bit, "cr_offset": cr, "rbsp_stop_bit": stop_bit,
                        "rbsp_bytes": len(rbsp), "nal_header_offset": nal.end()}
        if pps_id == 3:
            tests["truncated-pps"] = data[:begin + 60]
    require(set(info) == {2, 3}, "expected both original Sony parameter sets")
    return info


def compile_model(args, sealed, baseline, *, model_top=TOP, cpp_driver=driver, pps_top=top, extra_sources=()):
    sources = {}
    for name, expected in sealed["compiled_rtl_sha256"].items():
        if name in ("au0_cycle_profile.sv", "au0_context_handoff_profile.sv"):
            continue
        original = source_path(name, expected, args.native, args.context, args.bypass)
        if name in (f"{RP}.sv", f"{RP}.cpp"):
            is_rtl = name.endswith(".sv")
            path = args.output / (name if is_rtl else f"{model_top}.cpp")
            path.write_text((decoder if is_rtl else cpp_driver)(original.read_text()))
            sources[path.name] = path
        else:
            sources[name] = original
    for original, transform, name in ((INGRESS / "avc_header_prefix.sv", prefix, "avc_header_prefix.sv"),
                                      (INGRESS / "ingress_tb.sv", framer_wrapper, "ingress_tb.sv"),
                                      (OLD / "sony_au0_ingress_tb.sv", pps_top, f"{TOP}.sv")):
        require(digest(original) == baseline["source_sha256"][original.name], f"prior ingress source {original.name} changed")
        path = args.output / name
        path.write_text(transform(original.read_text()))
        sources[name] = path
    for path in (HERE / "avc_sony_live_pps.sv", SCALING / "avc_pps_scaling_lists.sv", INGRESS / "avc_annexb_rbsp.sv"):
        sources[path.name] = path
    for path in extra_sources:
        require(path.name not in sources, f"duplicate staged source {path.name}")
        sources[path.name] = path
    require(digest(sources["avc_annexb_rbsp.sv"]) == baseline["source_sha256"]["avc_annexb_rbsp.sv"],
            "prior Annex B framer changed")
    helpers = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helpers["resolve_tool"](args.verilator)
    options = [verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
               "--output-split", "10000", "--output-split-cfuncs", "1000",
               "--Mdir", args.output / "obj", "--top-module", model_top, f"-I{AVC / 'cabac'}",
               args.native / "lint.vlt", *sources.values()]
    with (args.output / "rtl-build.log").open("xb") as log:
        subprocess.run(options, stdout=log, stderr=subprocess.STDOUT, env=helpers["verilator_environment"](verilator),
                       check=True, timeout=240)
    return args.output / "obj" / f"V{model_top}", {name: digest(path) for name, path in sources.items()}


def verify_metadata(lines, pps):
    collected = {}
    finished = {}
    for row in lines:
        tag, *values = row.split()
        if tag == "WEIGHT":
            packet_id, matrix, index, weight = map(int, values)
            coords = (matrix, index)
            bank = collected.setdefault(packet_id, {})
            require(packet_id in pps and coords not in bank and 0 < weight <= 255 and packet_id not in finished,
                    "PPS reported a repeated or out-of-range weight")
            bank[coords] = weight
        elif tag == "PPS":
            packet_id, error, cb, cr, start, end = map(int, values)
            require(packet_id not in finished, "PPS was published twice")
            finished[packet_id] = {"error": error, "cb_offset": cb, "cr_offset": cr,
                                   "scaling_start_rbsp_bit": start, "scaling_end_rbsp_bit": end}
            if not error:
                expected = pps[packet_id]
                bank = collected[packet_id]
                raster = bytes(bank[key] for key in sorted(bank))
                require(len(raster) == 224 and sha256(raster).hexdigest() == expected["raster_sha256"] and
                        (cb, cr, start, end) == (expected["cb_offset"], expected["cr_offset"], expected["start_rbsp_bit"],
                                                expected["second_chroma_qp_offset_rbsp_bit"]),
                        f"live PPS {packet_id} differs from the independent matrix or QP offset")
                finished[packet_id]["raster_sha256"] = sha256(raster).hexdigest()
    return finished


def replay(args, model, vectors, label, gap, data, pps, native, expected_strip, baseline):
    out = args.output / f"{label}-gap-{gap}"
    out.mkdir(mode=0o700)
    compressed, pic, path = out / "private.au0.h264", out / "private-strip.i420", out / "model.log"
    compressed.write_bytes(data)
    with path.open("xb") as log:
        process = subprocess.run([model, vectors, str(gap), pic, compressed, str(native["pps_id"]), label],
                                 stdout=log, stderr=subprocess.STDOUT, cwd=out, timeout=300)
    lines = path.read_text().splitlines()
    require(process.returncode == 0, lines[-1] if lines else "native live PPS model returned an error")
    published = verify_metadata(lines, pps)
    expected_pps = [] if label == "missing-pps" else [(2, 0), (3, int(label == "truncated-pps"))]
    require([(pps_id, val["error"]) for pps_id, val in published.items()] == expected_pps,
            "live PPS success or rejection order differs")
    result = {"scenario": label, "gap_cycles": gap, "compressed_input_bytes": len(data),
              "compressed_input_sha256": digest(compressed), "model_log_sha256": digest(path), "pps": published}
    if label == "complete":
        _, cabac, qp, pps_id, header_cycles = next(line.split() for line in lines if line.startswith("HEADER "))
        _, ar_range, offset = next(line.split() for line in lines if line.startswith("SEED "))
        _, cycles, macroblocks, samples = lines[-1].split()
        require((int(cabac), int(qp), int(pps_id), int(ar_range), int(offset)) == (5, 17, 3, 510, 503) and
                int(macroblocks) == 3840 and int(samples) == len(expected_strip) and pic.read_bytes() == expected_strip,
                "live PPS VCL1 differs from its independent stock strip or source state")
        control = next(row for row in baseline["observations"] if row["scenario"] == label and row["gap_cycles"] == gap)
        require(digest(pic) == control["stock_i420_strip_sha256"], "live PPS integration changed sealed VCL1 output")
        result.update(cabac_start_byte=int(cabac), slice_qp_y=int(qp), cabac_initial_offset=int(offset),
                      header_accepted_cycle=int(header_cycles), cycles_through_last_pixels=int(cycles),
                      additional_cycles=int(cycles) - control["cycles_through_last_pixels"],
                      macroblocks=int(macroblocks), stock_i420_strip_sha256=digest(pic))
    else:
        _, status, accepted, provisional = lines[-1].split()
        expected = {"missing-pps": (4, 0), "truncated-pps": (6, 0), "truncated-payload": (1, 1)}[label]
        require((int(status), int(accepted)) == expected and not pic.exists(), "malformed source published a strip")
        result.update(error_status=int(status), accepted_vcl_headers=int(accepted), provisional_pixel_blocks=int(provisional))
    print(out.name, result.get("cycles_through_last_pixels", result.get("error_status")), flush=True)
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "context", "bypass", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    oracle, native, sealed, baseline = (json.loads(path.read_text()) for path in (ORACLE, NATIVE, CANDIDATE, LIVE_RECEIPT))
    require(digest(args.native / NATIVE.name) == digest(NATIVE) == sealed["fresh_native_proof_sha256"] and
            digest(args.context / CANDIDATE.name) == digest(CANDIDATE), "native AU0 or context handoff proof differs")
    vectors = args.native / "private-picture-vectors.txt"
    require(digest(vectors) == sealed["native_vectors_sha256"], "sealed original AU0 vectors differ")
    stock = (args.oracle / "stock.i420").read_bytes()
    require(sha256(stock).hexdigest() == oracle["stock_and_instrumented_i420_sha256"], "independent stock AU0 changed")
    full_y, strip_y = 3840 * 2160, 3840 * 256
    cb, cr = full_y, full_y + full_y // 4
    strip = stock[:strip_y] + stock[cb:cb + strip_y // 4] + stock[cr:cr + strip_y // 4]
    tests, native_input = packet(args, oracle, native["native_slice_boundaries"][0])
    pps = source_pps(tests)
    args.output.mkdir(mode=0o700)
    model, compiled = compile_model(args, sealed, baseline)
    result = {"schema": "hawkeye-sony-au0-live-pps-first-vcl-v1", "native_access_unit": 0, "original_vcl": 1,
              "physical": False, "fixture_supplies_reconstruction_metadata": False,
              "prior_ingress_sha256": digest(LIVE_RECEIPT), "prior_matrix_oracle_sha256": digest(SCALE_RECEIPT),
              "source": native_input, "pps": pps, "original_positive_terminate": baseline["original_positive_terminate"],
              "source_sha256": compiled, "observations": []}
    for label, gap in (("complete", 0), ("complete", 3), ("missing-pps", 0), ("truncated-payload", 0), ("truncated-pps", 0)):
        result["observations"].append(replay(args, model, vectors, label, gap, tests[label], pps, native_input, strip, baseline))
        (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
