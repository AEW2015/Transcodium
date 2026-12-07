#!/usr/bin/env python3
"""Rebuild the donor ProRes replay at a selected codec clock and measure stage service."""

import argparse
from fractions import Fraction
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import runpy
import subprocess


TOP = "Vprores_concurrent_h2d_test_top"
DECODE = ("prores_concurrent_h2d_test_top__DOT__backend__DOT__backend__DOT__source__DOT__"
          "source__DOT__packet__DOT__decoder__DOT__decode__DOT__")
ENTROPY = DECODE + "plane__DOT__entropy__DOT__"
SCALED_FRAME_BYTES = 1920 * 1080 * 3 // 2


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def replace(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"The donor harness changed around {before!r}")
    return source.replace(before, after)


def instrument(source, paired):
    include = f'#include "{TOP}.h"\n'
    source = replace(source, include, include + f'#include "{TOP}___024root.h"\n')
    source = replace(source, "struct Frame {\n", """struct Frame {
    std::uint64_t accepted_pairs=0, fallback_tokens=0, entropy_fifo_stalls=0;
    std::uint64_t plane_admission_stalls=0, pixel_stalls=0;
""")
    edge = "        if(cr&&!d.rst) codec_handshakes();\n"
    pair_ready = f"core.{ENTROPY}pair_ready" if paired else "false"
    source = replace(source, edge, f"""        if (cr && !d.rst && decoder_frame) {{
            constexpr unsigned PlaneStart = 4;
            const auto& core = *d.rootp;
            auto& f = frames[*decoder_frame];
            const bool push = core.{ENTROPY}token_push;
            const bool pop = core.{ENTROPY}token_pop;
            const bool pair = {pair_ready};
            f.accepted_pairs += push && pair;
            f.fallback_tokens += push && !pair;
            f.entropy_fifo_stalls += core.{ENTROPY}active && core.{ENTROPY}token_valid && !pop;
            f.plane_admission_stalls += core.{DECODE}state == PlaneStart && !core.{DECODE}plane_start_ready;
            f.pixel_stalls += core.{DECODE}plane_pixel_valid && !core.{DECODE}__Vcellinp__plane__pixel_ready;
        }}
""" + edge)
    counter = '                     <<" packet_ar="<<f.packet_ar<<" packet_r="<<f.packet_r;\n'
    return replace(source, counter, counter + """            std::cout<<" accepted_pairs="<<f.accepted_pairs<<" fallback_tokens="<<f.fallback_tokens
                     <<" entropy_fifo_stalls="<<f.entropy_fifo_stalls
                     <<" plane_admission_stalls="<<f.plane_admission_stalls<<" pixel_stalls="<<f.pixel_stalls
                     <<" hd_aw="<<f.hd_aw<<" hd_reader_r="<<f.hd_reader_r<<" output_aw="<<f.output_aw;
""")


def credit_wrap_host(source):
    # GTS carries a three-bit credit type and a 16-bit rolling absolute limit.
    source = replace(source, "        dut.gts_credit_data=(kind<<16)|(used[kind]+(kind==1 ? 4 : 3));",
                     "        dut.gts_credit_data=(kind<<16)|std::uint16_t(used[kind]+(kind==1 ? 4 : 3));")
    source = replace(source, "    void take_request(const Top& dut) {", """    bool has_credit(unsigned kind, unsigned maximum) const {
        const auto available=std::uint16_t(advertised[kind]-used[kind]);
        return available>0 && available<=maximum;
    }

    void take_request(const Top& dut) {""")
    source = replace(source, "used[0]<advertised[0]&&used[4]<advertised[4]", "has_credit(0,3)&&has_credit(4,3)")
    return replace(source, 'require(used[1]<advertised[1],"native read or fence exceeded shared credit");',
                   'require(has_credit(1,4),"native read or fence exceeded shared credit");')


def capture_scaled_surface(source):
    source = replace(source, "struct Picture {", "static std::ofstream scaled_capture;\n\nstruct Picture {")
    anchor = "            f.reader_begin=time;"
    source = replace(source, anchor, """            const auto pixels=&*at(Hd[slot]);
            scaled_capture.write(reinterpret_cast<const char*>(pixels), HdBytes);
            require(scaled_capture.good(), "failed to capture the fenced NV12 surface");
""" + anchor)
    anchor = '    require(cases.good()&&output.good(),"unable to open fixture table or capture file");'
    return replace(source, anchor, anchor + """
    scaled_capture.open(std::string(argv[3])+".nv12", std::ios::binary);
    require(scaled_capture.good(), "unable to open scaled surface capture");""")


def link(build, out, period, profile, *, credit_wrap=False, watchdog_ps=260_000_000_000, capture_scaled=False):
    manifest = json.loads((build / "build-inputs.json").read_text())
    sources = build / "sources"
    if any(digest(sources / name) != value for name, value in manifest["built_sources"].items()):
        raise ValueError("Simulator source hashes differ from the build manifest")
    source = replace((sources / "concurrent_tb.cpp").read_text(), "CodecPeriod=10000,", f"CodecPeriod={period},")
    source = replace(source, '"concurrent ProRes and D2H completion watchdog",260000000000ULL);',
                     f'"concurrent ProRes and D2H completion watchdog",{watchdog_ps}ULL);')
    decoder = (sources / "prores_coefficients.sv").read_text()
    if profile:
        source = instrument(source, "pair_ready" in decoder)
    if capture_scaled:
        source = capture_scaled_surface(source)
    if credit_wrap:
        host = out / "native_host.hpp"
        host.write_text(credit_wrap_host((sources / host.name).read_text()))
    harness = out / "concurrent_tb.cpp"
    harness.write_text(source)
    obj = build / "obj"
    makefile = (obj / f"{TOP}.mk").read_text()
    include = Path(re.search(r"(?m)^VERILATOR_ROOT = (.*)$", makefile)[1]) / "include"
    if "VM_USER_CFLAGS = \\\n\n" not in makefile:
        raise ValueError("The pinned simulator now has extra compiler flags")
    archive = obj / f"{TOP}__ALL.a"
    binary = out / TOP
    command = ["g++", "-Os", "-I", sources, f"-I{obj}", f"-I{include}", f"-I{include / 'vltstd'}", harness,
               obj / "verilated.o", obj / "verilated_threads.o", archive, "-pthread", "-latomic", "-o", binary]
    save_json(out / "link-command.json", list(map(str, command)))
    with (out / "link.log").open("wb") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
    provenance = {"rtl_archive_sha256": digest(archive), "simulator_sha256": digest(binary),
                  "harness_sha256": digest(harness)}
    if credit_wrap:
        provenance["host_harness_sha256"] = digest(host)
    return binary, provenance


def per_frame(result, frame_number, source_packet):
    frame = result["events"][f"camera_{frame_number}"]
    next_frame = result["events"].get(f"camera_{frame_number + 1}")
    codec_period = result["reported_timing_ps"]["codec_period_ps"]
    start, decode, ready, av1, done, fence = (frame[key] for key in (
        "load_submit_ps", "decode_begin_ps", "last_hd_b_ps", "reader_begin_ps", "complete_ps", "output_retire_ps"))
    metrics = {"source_timestamp_seconds": str(Fraction(source_packet["pts"]) * Fraction(result["input_time_base"])),
               "ingress_to_egress_ms": (fence - start) / 1e9, "decode_scale_ms": (ready - decode) / 1e9,
               "decode_scale_codec_periods": (ready - decode) / codec_period,
               "av1_through_egress_write_ms": (done - av1) / 1e9}
    if next_frame:
        metrics["observed_av1_start_interval_ms"] = (next_frame["reader_begin_ps"] - av1) / 1e9
        metrics["next_av1_start_after_present_complete_ms"] = (next_frame["reader_begin_ps"] - done) / 1e9
        metrics["next_decode_start_before_present_av1_complete_ms"] = (done - next_frame["decode_begin_ps"]) / 1e9
    if "accepted_pairs" in frame:
        metrics["entropy"] = {key: frame[key] for key in ("accepted_pairs", "fallback_tokens", "entropy_fifo_stalls",
                                                           "plane_admission_stalls", "pixel_stalls")}
        # Counts represent physical 32-byte beats. End beats can carry fewer valid bytes.
        metrics["ddr_transfer_bytes"] = {label: frame[key] * 32 for label, key in (
            ("compressed_upload", "load_b"), ("compressed_decode_read", "packet_r"), ("scaled_write", "hd_aw"),
            ("scaled_encode_read", "hd_reader_r"), ("encoded_write", "output_aw"), ("encoded_download", "d2h_r"))}
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--donor", type=Path, required=True)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--fixture", choices=("original", "held-out"), required=True)
    parser.add_argument("--period-ps", type=int, default=10000)
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--capture-scaled", action="store_true", help="Save fenced 1080p NV12 from simulated DDR")
    args = parser.parse_args()
    if args.period_ps < 5000:
        parser.error("Choose a codec period of at least 5000 ps")
    donor, out, build = (path.resolve() for path in (args.donor, args.out, args.build))
    prores = donor / "work/prores"
    oracle = runpy.run_path(str(prores / "dual-packet-slot-next/replay.py"))
    fixture, expected, pins = oracle["INPUTS"][args.fixture]
    if any(digest(path) != value for path, value in pins.items()):
        raise ValueError("A donor fixture hash changed")
    reference = json.loads((fixture / "result.json").read_text())
    capture_oracle = expected.read_bytes()
    if sha256(capture_oracle).hexdigest() != reference["obu_sha256"]:
        raise ValueError("The output oracle hash changed")
    out.mkdir(parents=True)
    binary, provenance = link(build, out, args.period_ps, args.profile, capture_scaled=args.capture_scaled)
    command = [binary, fixture / "cases.txt", expected, out / "capture.obu", "overlap", "5000", "300000"]
    save_json(out / "command.json", list(map(str, command)))
    with (out / "trace.log").open("wb") as trace:
        subprocess.run(command, stdout=trace, stderr=subprocess.STDOUT, check=True, timeout=900)
    result = oracle["verify_run"](out, args.fixture, "overlap", capture_oracle, reference, 300,
                                  codec_period_ps=args.period_ps)
    clip = "uhd30-camera-derived" if args.fixture == "original" else "held-out-camera-15s"
    source = json.loads((prores / clip / "reference/manifest.json").read_text())
    result.update(provenance, input_time_base=source["time_base"], input_fixtures_sha256={str(path): value
                  for path, value in pins.items()}, trace_sha256=digest(out / "trace.log"))
    result["per_frame"] = [per_frame(result, i, packet) for i, packet in enumerate(source["packets"])]
    if args.capture_scaled:
        surface = out / "capture.obu.nv12"
        expected_scaled = sha256()
        for line in (fixture / "cases.txt").read_text().splitlines():
            _, _, _, _, reference_surface, offset, _ = line.split()
            with Path(reference_surface).open("rb") as nv12:
                nv12.seek(int(offset))
                expected_scaled.update(nv12.read(SCALED_FRAME_BYTES))
        if digest(surface) != expected_scaled.hexdigest():
            raise ValueError("Fenced NV12 capture differs from the independent oracle")
        result["scaled_capture_sha256"] = digest(surface)
    result["margin_to_40fps_completion_gap_ms"] = 25 - result["worst_intervals_ms"]["native_release"]
    save_json(out / "result.json", result)
    print(out / "result.json", flush=True)


if __name__ == "__main__":
    main()
