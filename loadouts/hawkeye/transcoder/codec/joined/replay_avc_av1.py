#!/usr/bin/env python3
"""Replay fixed 1080p PCM-IDR AVC straight through the DDR and AV1 RTL."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess

from replay_prores_pcm import BUILD, FFMPEG, HERE, TRANSCODER, avc_nv12_source, codec_model_clock, digest, replace, replace_region


def prepare(out):
    decoded = BUILD / "hawkeye-codec/avc-intra-pcm-decode"
    av1 = BUILD / "hawkeye-codec/avc-pcm-to-av1"
    inputs = json.loads((decoded / "result.json").read_text())
    expected = json.loads((av1 / "result.json").read_text())
    rawfile = decoded / "rtl-decoded.i420"
    oracle = av1 / "hardware.obu"
    if digest(rawfile) != inputs["rtl_decoded_sha256"] or digest(oracle) != expected["obu_sha256"]:
        raise ValueError("Pinned AVC or AV1 oracle changed")
    luma_size = 1920 * 1080
    chroma_size = luma_size // 4
    frame_size = luma_size + 2 * chroma_size
    nv12 = out / "oracle.nv12"
    with rawfile.open("rb") as raw, nv12.open("wb") as output:
        for _ in range(expected["frames"]):
            frame = raw.read(frame_size)
            if len(frame) != frame_size:
                raise ValueError("AVC reference is truncated")
            uv = bytearray(2 * chroma_size)
            uv[::2] = frame[luma_size:luma_size + chroma_size]
            uv[1::2] = frame[luma_size + chroma_size:]
            output.write(frame[:luma_size])
            output.write(uv)
        if raw.read(1):
            raise ValueError("Unaccounted AVC reference pictures")
    cases = out / "cases.txt"
    entries = [job for job in inputs["jobs"] if job["status"] == 0]
    rejected = [inputs["jobs"][1], inputs["jobs"][4]]
    with cases.open("w") as table:
        for index, (job, frame) in enumerate(zip(entries, expected["frame_id_bytes_cycles_to_last_cycles_to_first"], strict=True)):
            path = decoded / f"{job['case']}.h264"
            print(job["case"], path, 0, job["input_bytes"], nv12, frame_size * index, frame[1], file=table)
        for job in rejected:
            print(job["case"], decoded / f"{job['case']}.h264", 0, job["input_bytes"], nv12, 0, 0, file=table)
    shutil.copyfile(decoded / "avc_intra_pcm_headers.svh", out / "avc_intra_pcm_headers.svh")
    return cases, oracle, expected


def build(base, out, period_ps, build_sim, decoder):
    options = json.loads((base / "build-inputs.json").read_text())
    original = base / "sources"
    if {path.name: digest(path) for path in original.iterdir()} != options["built_sources"]:
        raise ValueError("Raster AV1 sources changed since the verified build")
    staged = out / "sources"
    staged.mkdir()

    def write(name, source):
        path = staged / name
        path.write_text(source)
        return path

    scale = avc_nv12_source((original / "prores_memory_scale.sv").read_text())
    memory = (original / "prores_memory_av1.sv").read_text()
    memory = replace(memory, "module prores_memory_av1 (", "module avc_memory_av1 (")
    memory = replace(memory, "    prores_memory_scale source (", "    avc_memory_nv12 source (")
    egress = (original / "prores_av1_output_stage.sv").read_text()
    egress = replace(egress, "module prores_av1_output_stage (", "module avc_av1_output_stage (")
    egress = replace(egress, "    prores_memory_av1 source (", "    avc_memory_av1 source (")
    lane = (TRANSCODER / "prores_av1_persona_lane.sv").read_text()
    lane = replace(lane, "module prores_av1_persona_lane #(", "module avc_av1_persona_lane #(")
    lane = replace(lane, "    prores_av1_output_stage core (", "    avc_av1_output_stage core (")
    top = (TRANSCODER / "av1/prores_lane_sim.sv").read_text()
    top = replace(top, "    prores_av1_persona_lane #", "    avc_av1_persona_lane #")

    bench = (TRANSCODER / "av1/prores_lane_sim.cpp").read_text()
    bench = replace(bench, "private:\n    Vprores_lane_sim dut;", """    void rejected(const Picture& frame, unsigned sequence, unsigned status, unsigned expected_writes) {
        const auto writes_before = write_beats;
        std::copy(frame.compressed.begin(), frame.compressed.end(), ddr.begin());
        std::fill_n(ddr.begin() + OutputOffset - 64, 65536 + 128, Guard);
        submit(frame, sequence, false, false);
        wait_for([this] { return dut.result_valid; }, "AVC parser rejection");
        check(dut.result_sequence == sequence && dut.status == status && !dut.output_length &&
              !dut.keyframe && !dut.recovery_required, "AVC rejection status changed");
        check(reads.empty() && replies.empty() && !aw && !w, "AVC rejection stranded DDR debt");
        check(write_beats - writes_before == expected_writes, "unexpected provisional AVC surface writes");
        check(guarded(OutputOffset - 64, 65536 + 128), "AVC rejection changed the output window");
        step();
        check(dut.quiesced, "rejected AVC picture held a lease");
        std::cout << frame.name << " sequence=" << sequence << " status=" << status
                  << " provisional_write_beats=" << expected_writes << '\\n';
    }

private:
    Vprores_lane_sim dut;""")
    bench = replace(bench, 'check(frames.size() == 6, "expected a six-picture ProRes replay")',
                    'check(frames.size() == 9, "expected seven accepted jobs and two AVC errors")')
    bench = replace_region(bench, "    for (unsigned i = 0; i < frames.size(); ++i)",
                           "#endif\n    std::cout", """    simulation.run(frames[0], 2, false, true, capture);
    simulation.rejected(frames[7], 3, 0xa0, 0);
    simulation.rejected(frames[8], 4, 0xa3, 97200);
    for (unsigned i = 1; i < 7; ++i)
        simulation.run(frames[i], i + 4, false, i % 3 == 0, capture);
""")
    bench = codec_model_clock(bench, period_ps)
    new_sources = {
        "avc_memory_nv12.sv": scale, "avc_memory_av1.sv": memory, "avc_av1_output_stage.sv": egress,
        "avc_av1_persona_lane.sv": lane, "prores_lane_sim.sv": top, "prores_lane_sim.cpp": bench,
    }
    top_index = options["command"].index("--top-module")
    replaced = {"prores_memory_scale.sv", "prores_memory_av1.sv", "prores_av1_output_stage.sv"}
    sources = [original / Path(arg).name for arg in options["command"][top_index + 2:]
               if Path(arg).suffix in (".sv", ".v") and Path(arg).name not in replaced]
    sources.extend((TRANSCODER / "hawkeye_frame_pkg.sv", TRANSCODER / "codec_lane_control.sv",
                    HERE / "avc_pcm_nv12_packet.sv", write("avc_intra_pcm_decode1080.sv", decoder.read_text())))
    sources.extend(write(name, text) for name, text in new_sources.items())
    command = options["command"][:top_index] + ["--top-module", "prores_lane_sim", f"-I{out}"] + list(map(str, sources))
    command[command.index("--Mdir") + 1] = str(out / "obj")
    command[command.index("-j") + 1] = "3"
    tool = Path(command[0])
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    if build_sim:
        with (out / "build.log").open("w") as log:
            subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    return command, {str(path): digest(path) for path in sources}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--period-ps", type=int, choices=(8000, 10000), default=10000)
    parser.add_argument("--stage-only", action="store_true")
    parser.add_argument("--decoder", type=Path, default=TRANSCODER / "codec/avc_intra_pcm_decode1080.sv")
    parser.add_argument("--base", type=Path, default=BUILD / "hawkeye-integration/skip-headers")
    options = parser.parse_args()
    out = options.output.resolve()
    out.mkdir(parents=True)
    cases, oracle, expected = prepare(out)
    build_command, sources = build(options.base.resolve(), out, options.period_ps, build_sim=not options.stage_only,
                                   decoder=options.decoder.resolve())
    if options.stage_only:
        stage_sources = {path: sha for path, sha in sources.items()
                         if Path(path).suffix in (".sv", ".v") and
                         Path(path).name not in ("prores_lane_sim.sv", "prores_concurrent_h2d_test_top.sv")}
        stage = {"top_module": "avc_av1_persona_lane", "sources": stage_sources, "include_path": str(out),
                 "descriptor_input_max_bytes": 0x800000, "descriptor_output_capacity_bytes": 0x10000,
                 "descriptor_output_offset": 0xB40000, "fixture_table": str(cases), "bitstream_oracle": str(oracle)}
        (out / "stage-sources.json").write_text(json.dumps(stage, indent=2) + "\n")
        print(out / "stage-sources.json")
        return
    av1 = out / "capture.obu"
    replay = [str(out / "obj/Vprores_lane_sim"), str(cases), str(oracle), str(av1)]
    with (out / "replay.log").open("w") as log:
        subprocess.run(replay, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=1200)
    if digest(av1) != digest(oracle):
        raise ValueError("Joined AVC→AV1 output differed from the staged independent oracle")
    hashes = {}
    for decoder in ("libdav1d", "libaom-av1"):
        raw = out / f"{decoder}.i420"
        subprocess.run([str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-f", "obu", "-c:v", decoder,
                        "-i", str(av1), "-pix_fmt", "yuv420p", "-f", "rawvideo", str(raw)], check=True)
        hashes[decoder] = digest(raw)
    if hashes != expected["stock_decoder_sha256"]:
        raise ValueError("AV1 reconstructed surfaces differ")
    receipt = {"scope": "Native 1080p AVC PCM IDR to fenced AV1 on one persona RTL over modeled DDR",
               "pictures": 7, "rejections": 2, "clock_model_mhz": {"codec": 1_000_000 / options.period_ps, "ddr": 200},
               "ddr_delay_ns": {"read": 300, "write": 80}, "build": build_command, "sources": sources,
               "replay": replay, "capture_sha256": digest(av1), "decoders": hashes,
               "scaled_nv12_sha256": digest(out / "oracle.nv12"),
               "trace_sha256": digest(out / "replay.log")}
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(out / "result.json", flush=True)


if __name__ == "__main__":
    main()
