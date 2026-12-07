"""Replay the existing AVC PCM and AV1 cores on generic Verilator interfaces."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from codec_controls import binary_record, check, ffmpeg, file_sha256


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCU = ROOT / "boards" / "scu200" / "source"
BOARD_TEST = SCU / "tests" / "codec-coverage"
STREAMING = ROOT / "streaming"
sys.path[:0] = [str(STREAMING), str(BOARD_TEST), str(ROOT / "benchmarks" / "agilex5")]
import avc_fixture
from benchmark import frame_budget, model_version, netlist_cells
from score_quality import psnr_summary, score, summary
from test import build_model, verilator_command


WIDTH, HEIGHT, FPS = 1920, 1080, 30
CLOCKS = (100, 200)
AVC_RTL = [SCU / "rtl" / "avc" / "avc_pcm.sv"]
AV1_RTL = [SCU / "rtl" / "common" / f"{part}.sv"
           for part in ("color_hd_spatial", "tile_size_counter", "entropy_step", "tile_bytes")]
AVC_TB = BOARD_TEST / "avc_tb.cpp"
AV1_TB = BOARD_TEST / "native_av1.cpp"
TIME = STREAMING / "verilator_time.cpp"
AV1_PARAMS = ("INTER_RESIDUALS=1", "EXACT_RATE=1")


def progress(text, prefix):
    if not all(line.startswith(prefix) for line in text.splitlines()):
        raise ValueError(f"unexpected model output for {prefix}")
    rows = []
    for line in text.splitlines():
        values = dict(field.split("=", 1) for field in line.split()[1:])
        rows.append({key: value if key == "mode" else int(value) for key, value in values.items()})
    return rows


def models(args, directory):
    directory.mkdir()
    overlays = ("-Wno-fatal", "-Wno-DECLFILENAME")
    definitions = (
        ("avc_pcm_encode", AVC_RTL, AVC_TB, overlays),
        ("avc_pcm_decode", AVC_RTL, AVC_TB, (*overlays, "-CFLAGS", "-DAVC_DECODE")),
        ("color_hd_spatial", AV1_RTL, AV1_TB, (*overlays, *(f"-G{item}" for item in AV1_PARAMS))),
    )
    return {top: build_model(args, top, [*sources, bench, TIME], directory, options)
            for top, sources, bench, options in definitions}


def fixture(args, directory, lane):
    directory.mkdir()
    source = directory / "source.nv12"
    # Spatial texture and independent phase per lane. The altered first pixels
    # guarantee the AVC fixture exercises emulation-prevention insertion.
    check(ffmpeg(args.ffmpeg) + ["-f", "lavfi", "-i", f"testsrc2=size={WIDTH}x{HEIGHT}:rate={FPS}",
                                "-vf", f"hue=h={lane * 61},format=nv12", "-frames:v", str(args.frames),
                                "-c:v", "rawvideo", "-threads:v", "1", "-f", "rawvideo", str(source)])
    with source.open("r+b") as raw:
        raw.write(bytes((0, 0, 1, 0, 0, 3, 0, 0, 2, 0, 0, 0)))
    avc_fixture.generate(source, directory)
    pcm = []
    for number, frame in enumerate(avc_fixture.frames(directory / "input.pcm", 120 * 68 * 384)):
        path = directory / f"pcm-{number:02d}.bin"
        path.write_bytes(frame)
        pcm.append(path)
    if len(pcm) != args.frames:
        raise ValueError("AVC PCM preparation changed the frame count")
    return source, pcm


def decode(args, encoded, output, codec, format_name, pixel_format):
    check(ffmpeg(args.ffmpeg) + ["-threads:v", "1", "-c:v", codec, "-f", format_name, "-i", str(encoded),
                                "-an", "-threads:v", "1", "-c:v", "rawvideo", "-pix_fmt", pixel_format,
                                "-fps_mode", "passthrough", "-f", "rawvideo", str(output)])
    if output.stat().st_size != WIDTH * HEIGHT * 3 // 2 * args.frames:
        raise ValueError(f"{codec} decoded an incorrect number of samples")


def summarize_model(rows, cycles_key, outputs_key):
    cycles = [row[cycles_key] for row in rows]
    size = sum(row[outputs_key] for row in rows)
    return {"frames": len(rows), "per_frame": rows, "total_cycles": sum(cycles), "total_output_bytes": size,
            **frame_budget(len(rows), sum(cycles), max(cycles), CLOCKS)}


def replay(args, executables, lane, directory, inputs, quality):
    directory.mkdir()
    source, pcm = inputs
    avc_path = directory / "output.h264"
    av1_path = directory / "output.obu"
    decoded_pcm = directory / "restored.pcm"
    encoded_packets = [source.parent / f"packet-{index:02d}.h264" for index in range(args.frames)]
    start = time.perf_counter()
    encode_rows = progress(check([str(executables["avc_pcm_encode"]), str(avc_path), *map(str, pcm)]),
                           "SCU200_AVC_PCM_PASS mode=encode")
    decode_rows = progress(check([str(executables["avc_pcm_decode"]), str(decoded_pcm), *map(str, encoded_packets)]),
                           "SCU200_AVC_PCM_PASS mode=decode")
    av1_rows = progress(check([str(executables["color_hd_spatial"]), str(source), str(av1_path)]),
                        "SCU200_NATIVE_AV1_FRAME")
    elapsed = time.perf_counter() - start
    if any(len(rows) != args.frames for rows in (encode_rows, decode_rows, av1_rows)):
        raise ValueError("native RTL did not report all pictures")
    avc_hash, av1_hash = file_sha256(avc_path), file_sha256(av1_path)
    if (avc_hash != file_sha256(source.parent / "reference.h264") or
            file_sha256(decoded_pcm) != file_sha256(source.parent / "input.pcm")):
        raise ValueError("AVC PCM stream or decoded macroblocks differ from the independent fixture")
    avc = {"encode": summarize_model(encode_rows, "stalled_cycles_included", "output_bytes"),
           "decode": summarize_model(decode_rows, "stalled_cycles_included", "output_bytes"),
           "sha256": avc_hash}
    av1 = {"encode": summarize_model(av1_rows, "cycles", "bytes"), "sha256": av1_hash}
    if quality:
        avc_restored = directory / "avc.nv12"
        decode(args, avc_path, avc_restored, "h264", "h264", "nv12")
        source_hash = file_sha256(source)
        if file_sha256(avc_restored) != source_hash:
            raise ValueError("stock H.264 decode changed source samples")
        avc.update(decoded_sha256=source_hash, sample_mismatches=0, psnr_db="+inf")
        av1_decoded = directory / "capture.i420"
        av1_alternate = directory / "alternate.i420"
        decode(args, av1_path, av1_decoded, "libdav1d", "obu", "yuv420p")
        decode(args, av1_path, av1_alternate, "libaom-av1", "obu", "yuv420p")
        digest = file_sha256(av1_decoded)
        if digest != file_sha256(av1_alternate):
            raise ValueError("AV1 decoders disagree on visible samples")
        check(ffmpeg(args.ffmpeg) + ["-f", "rawvideo", "-pixel_format", "nv12", "-video_size", "1920x1080",
                                    "-framerate", str(FPS), "-i", str(source), "-pix_fmt", "yuv420p",
                                    "-c:v", "rawvideo", "-threads:v", "1", "-f", "rawvideo",
                                    str(directory / "reference.i420")])
        rows, vmaf_version = score(args.ffmpeg, directory)
        if len(rows) != args.frames:
            raise ValueError("AV1 quality report did not score all pictures")
        av1.update(decoded_sha256=digest, independent_decoders=["libdav1d", "libaom-av1"],
                   libvmaf_version=vmaf_version, vmaf_model="vmaf_v0.6.1",
                   vmaf=summary([row["vmaf"] for row in rows]),
                   psnr_db={plane: psnr_summary(rows, plane) for plane in ("y", "cb", "cr", "all")},
                   ssim={plane: summary([row["ssim"][plane] for row in rows]) for plane in ("y", "cb", "cr", "all")},
                   quality_per_frame=rows)
    return {"lane": lane, "source_sha256": file_sha256(source), "rtl_wall_seconds": round(elapsed, 6),
            "avc": avc, "av1": av1}


def synthesize(args, directory, top, sources, parameters=()):
    directory.mkdir()
    for path in sources:
        shutil.copyfile(path, directory / path.name)
    overrides = " ".join(f"-G {parameter}" for parameter in parameters)
    flow = (f"read_slang -j 1 --top {top} {overrides} " + " ".join(path.name for path in sources) + "\n"
            f"hierarchy -check -top {top}\nproc\nflatten\nopt\nmemory -nomap\nopt\ncheck -assert\n"
            "techmap\nopt\nabc -lut 6\ncheck -assert\nscc -expect 0\nwrite_json lut6.json\n")
    (directory / "flow.ys").write_text(flow, encoding="ascii")
    result = subprocess.run([args.yosys, "-Q", "-q", "-s", "flow.ys"], cwd=directory, text=True,
                            capture_output=True, timeout=180)
    if result.returncode:
        return {"status": "failed", "detail": " | ".join(result.stderr.strip().splitlines()[-8:])}
    cells = list(netlist_cells(directory / "lut6.json", top))
    allowed = {"$lut", "$mem_v2", "$scopeinfo"}
    unexpected = {cell["type"] for cell in cells if cell["type"] not in allowed and "DFF" not in cell["type"]}
    if unexpected:
        return {"status": "failed", "detail": f"unexpected unmapped cell types: {sorted(unexpected)}"}
    memories = [{"name": cell["parameters"]["MEMID"].lstrip("\\"),
                 "bits": int(cell["parameters"]["WIDTH"], 2) * int(cell["parameters"]["SIZE"], 2)}
                for cell in cells if cell["type"] == "$mem_v2"]
    return {"status": "mapped", "lut6_excluding_memories": sum(cell["type"] == "$lut" for cell in cells),
            "flip_flop_bits_excluding_memories": sum("DFF" in cell["type"] for cell in cells),
            "logical_memory_bits": sum(item["bits"] for item in memories), "logical_memories": memories}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--yosys", help="Yosys with the Slang SystemVerilog frontend")
    parser.add_argument("--frames", type=int, default=6)
    parser.add_argument("--streams", type=int, nargs="+", choices=(1, 2, 4), default=[1, 2, 4])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.frames < 2 or len(set(args.streams)) != len(args.streams):
        parser.error("use at least two frames and distinct stream counts")
    with tempfile.TemporaryDirectory(prefix="transcodium-native-codec-controls-") as temp:
        root = Path(temp)
        executable = models(args, root / "build")
        controls = [fixture(args, root / f"source-{lane}", lane) for lane in range(max(args.streams))]
        report = {"schema_version": 1, "size": [WIDTH, HEIGHT], "frames_per_stream": args.frames,
                  "clock_scenarios_mhz": CLOCKS, "source_fps": FPS,
                  "avc_profile": "Annex B I_PCM-only 8-bit 4:2:0",
                  "av1_profile": "32x32-subblock spatial mean, optional zero-motion LAST with exact rate choice",
                  "tools": {"verilator": model_version(verilator_command(args, "--version")),
                            "ffmpeg": check([args.ffmpeg, "-version"]).splitlines()[0],
                            "ffmpeg_binary": binary_record(args.ffmpeg)},
                  "source_sha256": {path.relative_to(ROOT).as_posix(): hashlib.sha256(
                      path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for path in
                      (*AVC_RTL, *AV1_RTL, AVC_TB, AV1_TB, TIME, Path(__file__))},
                  "replays": []}
        verified = {}
        for streams in sorted(args.streams, reverse=True):
            work = root / f"run-{streams}"
            work.mkdir()
            start = time.perf_counter()
            with ThreadPoolExecutor(max_workers=streams) as pool:
                jobs = [pool.submit(replay, args, executable, lane, work / str(lane), controls[lane], False)
                        for lane in range(streams)]
                rows = [job.result() for job in jobs]
            wall = time.perf_counter() - start
            for row in rows:
                key = row["lane"]
                hashes = row["avc"]["sha256"], row["av1"]["sha256"]
                if verified.setdefault(key, hashes) != hashes:
                    raise ValueError("RTL bitstream changed in concurrent host simulation")
            report["replays"].append({"streams": streams, "rtl_wall_seconds": round(wall, 6),
                                      "aggregate_host_verification_fps": round(streams*args.frames/wall, 4),
                                      "lanes": rows})
            print(f"{streams} parallel simulation lane(s) passed byte checks", flush=True)
        for lane in range(max(args.streams)):
            row = replay(args, executable, lane, root / f"quality-{lane}", controls[lane], True)
            if (row["avc"]["sha256"], row["av1"]["sha256"]) != verified[lane]:
                raise ValueError("quality replay bitstream changed")
            for case in report["replays"]:
                if lane < case["streams"]:
                    for codec in ("avc", "av1"):
                        case["lanes"][lane][codec].update({key: value for key, value in row[codec].items()
                                                           if key not in {"encode", "decode", "sha256"}})
        report["replays"].sort(key=lambda row: row["streams"])
        if args.yosys:
            report["tools"]["yosys"] = model_version([args.yosys, "-V"])
            report["generic_synthesis"] = {top: synthesize(args, root / top, top, files, parameters)
                                           for top, files, parameters in (
                                               ("avc_pcm_encode", AVC_RTL, ()), ("avc_pcm_decode", AVC_RTL, ()),
                                               ("color_hd_spatial", AV1_RTL, AV1_PARAMS))}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
