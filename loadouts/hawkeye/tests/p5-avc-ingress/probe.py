#!/usr/bin/env python3
"""Verify the exact P5 header rejection with private inputs and a stock control."""
from argparse import ArgumentParser
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
QUARTUS = HERE.parents[1] / "quartus"
RTL = QUARTUS / "avc-av1-1080p-native-duplex/codec-rtl/avc_intra_pcm_decode1080.sv"
HEADER = QUARTUS / "prores-hevc-1080p/pcm-rtl/avc_intra_pcm_headers.svh"
RTL_SHA = "f4171798f548b7446b6c52a3568ed58411b89e71277890ffbc732afeab85874e"
HEADER_SHA = "1ed76f491e426bba5007554f6ff9c861ee40122056a98e29cb660b4c3a4d77ee"
MEDIA_SHA = "9343f4e3b636fe0f972086d8b4d804793d05a231d959b0ad085b1fa8b8c1a298"
FIRST_AU_SHA = "b808b6d6613224e7c6e7cb327ac0b054237c5797ecf280b7ee0fe3377a88e2b5"
CONTROL_SHA = "8e1845a426eed89e03c02ec2c1acf5ea598b322407704e9f7648670dcd028194"
STOCK_SHA = "4db535df4776cab53dcbcf20dc44037dafeaeee77ad18b6622c7805d0c1bc3d3"


def digest(file):
    with file.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def check(file, checksum):
    if digest(file) != checksum:
        raise ValueError(f"{file.name} differs from its pinned input")


def run(args, cwd, name, *, env=None):
    with (cwd / name).open("wb") as log:
        subprocess.run(args, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    return (cwd / name).read_text()


def command(name):
    located = shutil.which(name)
    if located is None:
        raise ValueError(f"cannot find executable {name}")
    return Path(located).resolve()


def main(camera, control, output, ffmpeg, verilator):
    for file, expected in ((camera, MEDIA_SHA), (control, CONTROL_SHA), (RTL, RTL_SHA), (HEADER, HEADER_SHA)):
        check(file, expected)
    output.mkdir(mode=0o700, parents=True)
    annexb = output / "first-au.h264"
    stock = output / "control.i420"
    run([str(ffmpeg), "-hide_banner", "-nostdin", "-v", "error", "-i", str(camera), "-map", "0:v:0", "-frames:v", "1",
         "-c:v", "copy", "-bsf:v", "h264_mp4toannexb", "-f", "h264", str(annexb)], output, "extract.log")
    check(annexb, FIRST_AU_SHA)
    run([str(ffmpeg), "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-c:v", "h264", "-f", "h264",
         "-i", str(control), "-frames:v", "1", "-pix_fmt", "yuv420p", "-f", "rawvideo", str(stock)], output, "control.log")
    check(stock, STOCK_SHA)
    header_log = run([str(ffmpeg), "-hide_banner", "-nostdin", "-v", "info", "-f", "h264", "-i", str(annexb),
                      "-c", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"], output, "headers.log")
    fields = {field: list(map(int, re.findall(rf"\s{field}\s+[01]+ = (\d+)", header_log))) for field in
              ("profile_idc", "level_idc", "pic_width_in_mbs_minus1", "pic_height_in_map_units_minus1",
               "entropy_coding_mode_flag", "first_mb_in_slice")}
    expected = {"profile_idc": {100}, "level_idc": {51}, "pic_width_in_mbs_minus1": {239},
                "pic_height_in_map_units_minus1": {134}, "entropy_coding_mode_flag": {1}}
    if any(set(fields[name]) != values for name, values in expected.items()) or len(fields["first_mb_in_slice"]) != 8:
        raise ValueError("unexpected Sony header structure")
    first = annexb.read_bytes()
    nal_types = [first[match.end()] & 31 for match in re.finditer(rb"\x00\x00\x00\x01|\x00\x00\x01", first)]
    if nal_types.count(5) != 8 or first[10:12] != bytes((0x27, 100)):
        raise ValueError("expected eight IDR slices and the original High-profile SPS")

    env = dict(os.environ)
    vir = verilator.parent.parent / "share/verilator"
    if vir.is_dir() and verilator.with_name("verilator_bin").is_file():
        env.update(VERILATOR_ROOT=str(vir), VERILATOR_BIN="../../bin/verilator_bin")
    top = "p5_avc_ingress_tb"
    tb = HERE / f"{top}.sv"
    run([str(verilator), "--binary", "--timing", "--assert", "-Wno-fatal", "-j", "1", "--top-module", top,
         "--Mdir", str(output / "obj"), f"-I{HEADER.parent}", str(RTL), str(tb)], output, "build.log", env=env)
    transcript = run([str(output / "obj" / f"V{top}"), f"+sony={annexb}", f"+control={control}", f"+stock={stock}"],
                     output, "trace.log")
    matches = re.findall(r"^P5_INGRESS_RESULT case=(\d+) status=([\da-f]+) drain_bytes=(\d+) "
                         r"first_error_bytes=(\d+) samples=(\d+) stock_bytes=(\d+)$", transcript, re.M)
    rows = [dict(case=int(case), parser_status=int(status, 16), drained_bytes=int(consumed),
                 accepted_bytes_when_error_latched=int(first_error), provisional_samples=int(samples),
                 stock_visible_bytes_compared=int(checked))
            for case, status, consumed, first_error, samples, checked in matches]
    if rows != [
        dict(case=0, parser_status=32, drained_bytes=2227959, accepted_bytes_when_error_latched=11,
             provisional_samples=0, stock_visible_bytes_compared=0),
        dict(case=1, parser_status=0, drained_bytes=3149816, accepted_bytes_when_error_latched=0,
             provisional_samples=3133440, stock_visible_bytes_compared=3110400),
        dict(case=2, parser_status=32, drained_bytes=2227959, accepted_bytes_when_error_latched=11,
             provisional_samples=0, stock_visible_bytes_compared=0),
    ] or "P5_INGRESS_PASS" not in transcript:
        raise ValueError("exact parser probe did not retire all three cases")
    summary = {"scope": "exact P5 AVC input IDR parser RTL and stock control",
               "p5_parser_source_base_id": "75ee0d6d52ec950a49086432c474d3b9222b9886405a645563428ac62a6c6220",
               "rtl_sha256": RTL_SHA, "checked_header_sha256": HEADER_SHA, "testbench_sha256": digest(tb),
               "camera_media_sha256": MEDIA_SHA, "camera_first_au_sha256": FIRST_AU_SHA, "first_au_bytes": len(first),
               "camera_coded_size": [3840, 2160], "camera_sps_and_pps_fields": fields, "camera_nal_types": nal_types,
               "first_mismatch_zero_based_byte": 10, "sps_nal_header_actual_required": [39, 103],
               "sps_profile_idc_actual_required": [100, 66], "control_au_sha256": CONTROL_SHA,
               "ffmpeg_control_i420_sha256": STOCK_SHA, "cases": rows, "physical_run": False}
    (output / "result.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("camera_mp4", type=Path)
    parser.add_argument("supported_control_avc", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    cli = parser.parse_args()
    main(cli.camera_mp4.resolve(strict=True), cli.supported_control_avc.resolve(strict=True), cli.output.resolve(),
         command(cli.ffmpeg), command(cli.verilator))
