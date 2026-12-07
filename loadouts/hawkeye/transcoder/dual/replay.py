#!/usr/bin/env python3
"""Co-simulate two paired ProRes/AV1 RTL instances with a fixed-slot DDR model."""

import argparse
from fractions import Fraction
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import runpy
import subprocess


HERE = Path(__file__).resolve().parent
TOP = "Vprores_concurrent_h2d_test_top"
PICTURES = 6
PS_PER_SECOND = 1_000_000_000_000
PS_PER_MS = PS_PER_SECOND // 1000
WARMUP_PS = 1_000_000
CASES = {
    "unpaced": (0, False, 0, 0),
    "30-simultaneous": (30, False, 0, 0),
    "30-staggered": (30, True, 0, 0),
    "30-stall-b": (30, False, 43, 30),
    "40-simultaneous": (40, False, 0, 0),
    "40-staggered": (40, True, 0, 0),
}
OPTIONAL_CASES = {"40-stall-b": (40, False, 43, 30)}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Frozen harness changed near {old[:120]!r}")
    return text.replace(old, new)


def splice(text, first, last, new):
    start = text.index(first)
    return text[:start] + new + text[text.index(last, start):]


def instrument(source, period):
    source = replace(source, "#include <iostream>\n", "#include <iostream>\n#include <memory>\n")
    source = replace(source, "CodecPeriod=10000,", f"CodecPeriod={period},")
    source = replace(source, "class Replay {", '#include "ddr_model.hpp"\n\nclass Replay {')

    # Keep the donor's pin-level clocks, reset and guards. Execute one edge per
    # instance from the scheduler in place of the original run-to-end loop.
    source = splice(source, "    Replay(", "        d.memory_ready=1;", """    Replay(const std::array<Picture,FrameCount>& fixtures, std::ostream& capture,
           SharedDdr& ddr, unsigned stream, const std::array<Time, FrameCount>& arrivals)
        : fixtures(fixtures), capture(capture), ddr(ddr), stream(stream), arrivals(arrivals) {}

    ~Replay() {
        // The generated scope destructors unregister from the current context.
        Verilated::threadContextp(context.get());
        d.final();
    }

    bool done() const { return reported == FrameCount && d2h_reported == FrameCount; }
    Time next_edge() const { return std::min({next_codec, next_memory, next_pld}); }
    void step() {
        Verilated::threadContextp(context.get());
        edge();
    }

    void start() {
        Verilated::threadContextp(context.get());
""")
    source = splice(source, "        if(fault==Fault::Unowned||fault==Fault::UnknownId){",
                    "        require(!d.d2h_recovery_required&&!d.h2d_recovery_required&&!d.output_leases&&", """
        wait([&]{return probe_size_bounds();}, "codec aperture did not become ready", 1000000);
        feed_limit = FrameCount;
    }

    void verify() {
        require(done() && !d.recovery_required && !d.hd_leases && bus_idle(),
                "Codec failure or undrained AXI debts");
""")
    source = splice(source, "            if(frame){\n                const auto& prior=frames[frame-1];",
                    '            std::cout<<fixtures[frame].label', """
            require(f.load_submit >= arrivals[frame], "Frame uploaded before its scheduled arrival");
            if (frame >= 2)
                require(f.load_submit > frames[frame-2].last_packet_r
                        && f.load_submit > frames[frame-2].last_hd_b,
                        "Alternate compressed slot was overwritten before its generation drained");
""")
    source = replace(source, 'std::cout<<fixtures[frame].label<<" frame="<<frame',
                     'std::cout<<stream<<":"<<fixtures[frame].label<<" frame="<<frame')
    source = replace(source, '                     <<" packet_ar="<<f.packet_ar<<" packet_r="<<f.packet_r;',
                     """                     <<" packet_ar="<<f.packet_ar<<" packet_r="<<f.packet_r
                     <<" hd_aw="<<f.hd_aw<<" hd_reader_r="<<f.hd_reader_r<<" output_aw="<<f.output_aw
                     <<" arrival_ps="<<arrivals[frame];""")
    source = replace(source, 'std::cout<<"owners d2h_ar_while_codec_active="',
                     'std::cout<<"owners_"<<stream<<" d2h_ar_while_codec_active="')
    source = replace(source, '                 <<" simultaneous_clock_rises="<<simultaneous_rises<<\'\\n\';', """
                 <<" simultaneous_clock_rises="<<simultaneous_rises
                 <<" ddr_slots="<<memory_stats.grants
                 <<" ddr_eligible_without_grant="<<memory_stats.requested_without_grant
                 <<" ddr_eligible_during_stall="<<memory_stats.requested_during_stall
                 <<" ddr_read_write_contention="<<memory_stats.read_write_contention
                 <<" ddr_read_beats="<<memory_stats.read_beats
                 <<" ddr_write_beats="<<memory_stats.write_beats;
        for (unsigned id : {0u, 2u, 4u})
            std::cout << " ddr_read_wait_id" << id << "_ps=" << memory_stats.max_read_wait[id];
        for (unsigned id : {0u, 3u, 5u})
            std::cout << " ddr_write_wait_id" << id << "_ps=" << memory_stats.max_write_wait[id];
        std::cout << std::endl;""")
    source = replace(source, "    Vprores_concurrent_h2d_test_top d;", """    static std::unique_ptr<VerilatedContext> make_context() {
        auto context = std::make_unique<VerilatedContext>();
        context->threads(1);
        return context;
    }

    std::unique_ptr<VerilatedContext> context = make_context();
    Vprores_concurrent_h2d_test_top d{context.get()};""")
    source = replace(source, """    const Time memory_period,read_delay;
    const Fault fault;
    const bool write_contention,dual_packet,reset_overlap;""", """    SharedDdr& ddr;
    const unsigned stream;
    const std::array<Time, FrameCount>& arrivals;
    MemoryStats memory_stats;
    static constexpr Time memory_period = MemoryPeriod, read_delay = 300000;
    static constexpr Fault fault = Fault::None;
    static constexpr bool write_contention = false, dual_packet = true;""")
    source = replace(source, "    std::vector<std::uint8_t> ram=std::vector<std::uint8_t>(0x1000000+256,Guard);\n", "")
    source = splice(source, "        require(address>=Packet-64&&address<Packet-64+ram.size(),",
                    "    bool sentinel(", """        return ddr.at(stream, address);
    }
""")
    source = replace(source, "        if(d.rst||accepted==feed_limit)return;",
                     "        if(d.rst||accepted==feed_limit||time<arrivals[accepted])return;")
    source = replace(source, "        f.output_retire=time;\n", """        f.output_retire=time;
        capture.flush();
        std::cout << "fence_progress stream=" << stream << " frame=" << frame
                  << " output_retire_ps=" << time << std::endl;
""")

    # Deny *new* R/B offers off-slot while keeping a previously offered
    # response stable. Count a read beat when the DDR servicer stages it and
    # a write beat when W handshakes into that servicer.
    source = splice(source, "        d.awready=rng()%5>0;", "        d.bvalid=offered_b.has_value();", """
        const bool slot = ddr.granted(stream, time);
        memory_stats.grants += slot;
        const bool address_write_ready = rng()%5 > 0;
        const bool write_ready = rng()%7 > 1;
        const bool address_read_ready = rng()%5 > 0;
        d.awready = slot && address_write_ready;
        d.arready = slot && address_read_ready;
        if (d.wvalid && !memory_stats.write_eligible)
            memory_stats.write_eligible = time;

        std::optional<unsigned> eligible_read;
        if (!offered_r) {
            for (unsigned turn = 0; turn < reads.size(); ++turn) {
                const unsigned id = (memory_edges + turn) % reads.size();
                if (!reads[id].empty() && reads[id].front().due <= time) {
                    eligible_read = id;
                    break;
                }
            }
        }
        if (!slot && (eligible_read || d.wvalid)) {
            ++memory_stats.requested_without_grant;
            memory_stats.requested_during_stall += ddr.stalled(stream, time);
        }
        const bool eligible_write = d.wvalid && write_ready;
        const bool allocate_read = slot && eligible_read && (!eligible_write || memory_stats.prefer_read);
        memory_stats.read_write_contention += slot && eligible_read && eligible_write;
        d.wready = slot && write_ready && !allocate_read;
        if (allocate_read) {
            const auto id = *eligible_read;
            offered_r = id;
            auto& wait = memory_stats.max_read_wait[id];
            wait = std::max(wait, time - reads[id].front().due);
            ++memory_stats.read_beats;
            memory_stats.prefer_read = false;
            ddr.transfer(stream, time);
        }
        if (slot && !offered_b) {
            for (unsigned turn = 0; turn < replies.size(); ++turn) {
                const unsigned id = (memory_edges + turn) % replies.size();
                if (!replies[id].empty() && replies[id].front().due <= time) {
                    offered_b = id;
                    break;
                }
            }
        }
""")
    source = replace(source, """            if(d.wready){
                write_data.push_back(w);""", """            if(d.wready){
                ddr.transfer(stream, time);
                ++memory_stats.write_beats;
                memory_stats.prefer_read = true;
                memory_stats.accepted_write_wait = time - memory_stats.write_eligible.value_or(time);
                memory_stats.write_eligible.reset();
                write_data.push_back(w);""")
    source = replace(source, """        auto w=write_data.front();write_data.pop_front();
        require(a.byte%32==0""", """        auto w=write_data.front();write_data.pop_front();
        auto& wait = memory_stats.max_write_wait.at(a.id);
        wait = std::max(wait, memory_stats.accepted_write_wait);
        require(a.byte%32==0""")
    source = source[:source.index("int main(int argc,char** argv) try {")]
    return source + '#include "dual_driver.hpp"\n'


def build_simulator(build, out, period):
    manifest = json.loads((build / "build-inputs.json").read_text())
    sources, obj = build / "sources", build / "obj"
    if any(digest(sources / name) != value for name, value in manifest["built_sources"].items()):
        raise ValueError("Verilated model sources changed since the original build")
    if "pair_ready" not in (sources / "prores_coefficients.sv").read_text():
        raise ValueError("Supply a paired ProRes build")
    harness = out / "concurrent_tb.cpp"
    harness.write_text(instrument((sources / "concurrent_tb.cpp").read_text(), period))
    makefile = (obj / f"{TOP}.mk").read_text()
    include = Path(re.search(r"(?m)^VERILATOR_ROOT = (.*)$", makefile)[1]) / "include"
    if "VM_USER_CFLAGS = \\\n\n" not in makefile:
        raise ValueError("Replay archive requires a different link command")
    archive = obj / f"{TOP}__ALL.a"
    binary = out / "hawkeye_dual"
    command = ["g++", "-Os", "-I", HERE, "-I", sources, f"-I{obj}", f"-I{include}",
               f"-I{include / 'vltstd'}", harness, obj / "verilated.o", obj / "verilated_threads.o",
               archive, "-pthread", "-latomic", "-o", binary]
    save_json(out / "link-command.json", list(map(str, command)))
    with (out / "link.log").open("w") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
    with (out / "context-smoke.log").open("w") as log:
        subprocess.run([binary, "--context-smoke"], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=15)
    return binary, {"rtl_archive_sha256": digest(archive), "harness_sha256": digest(harness),
                    "simulator_sha256": digest(binary)}


def load_fixture(donor, verifier, name):
    files, expected, pins = verifier["INPUTS"][name]
    if any(digest(path) != value for path, value in pins.items()):
        raise ValueError(f"A pinned input changed in {name}")
    ref = json.loads((files / "result.json").read_text())
    if digest(expected) != ref["obu_sha256"]:
        raise ValueError(f"The reference capture changed in {name}")
    clip = {"original": "uhd30-camera-derived", "held-out": "held-out-camera-15s"}[name]
    source = donor / "work/prores" / clip / "reference/manifest.json"
    pts = json.loads(source.read_text())
    if len(pts["packets"]) != PICTURES:
        raise ValueError(f"Unexpected {name} picture count")
    return files / "cases.txt", expected, ref, {**pins, source: digest(source)}, pts


def schedule(fps, stagger):
    if fps == 0:
        return [[WARMUP_PS] * PICTURES for _ in range(2)]
    interval = Fraction(PS_PER_SECOND, fps)
    return [[WARMUP_PS + int(interval * index + (interval / 2 if stream and stagger else 0))
             for index in range(PICTURES)] for stream in range(2)]


def parse_trace(trace):
    events = {}
    for line in trace.read_text().splitlines():
        if not line.strip():
            continue
        name, *fields = line.split()
        if re.fullmatch(r"(?:[01]:camera_[0-5]|owners_[01])", name):
            if name in events:
                raise ValueError(f"Duplicate trace event {name}")
            events[name] = {key: int(value) for key, value in (field.split("=", 1) for field in fields)}
    if len(events) != 2 * (PICTURES + 1):
        raise ValueError(f"Incomplete trace in {trace}")
    return events


def peak_balance(enqueue, leave):
    deltas = sorted([(time, 1) for time in enqueue] + [(time, -1) for time in leave])
    depth, peak = 0, 0
    for _, delta in deltas:
        depth += delta
        peak = max(peak, depth)
    if depth != 0:
        raise ValueError("Queue ledger did not drain")
    return peak


def analyze_stream(out, events, stream, fixture, verifier, arrivals, playout_ps):
    _, expected, reference, _, source = fixture
    capture = out / f"capture-{stream}.obu"
    verified = verifier["verify_capture"](capture, expected.read_bytes(), reference, PICTURES)
    frames = [events[f"{stream}:camera_{index}"] for index in range(PICTURES)]
    output = capture.read_bytes()
    offset = 0
    for index, (frame, packet) in enumerate(zip(frames, source["packets"], strict=True)):
        arrival = arrivals[index]
        completion = frame["output_retire_ps"]
        if (frame["frame"] != index or frame["arrival_ps"] != arrival
                or arrival > frame["load_submit_ps"] >= completion or frame["native_fences"] != 1):
            raise ValueError(f"Invalid lifetime or completion for stream {stream}, sequence {index}")
        end = offset + frame["d2h_bytes"]
        frame["output_sha256"] = sha256(output[offset:end]).hexdigest()
        offset = end
        frame["source_pts"] = packet["pts"]
        frame["source_time_base"] = source["time_base"]
        frame["source_pts_seconds"] = str(Fraction(packet["pts"]) * Fraction(source["time_base"]))
        frame["scheduled_pts_seconds"] = (str(Fraction(arrival - WARMUP_PS, PS_PER_SECOND))
                                          if playout_ps else frame["source_pts_seconds"])
        frame["completion_latency_ms"] = (completion - arrival) / PS_PER_MS
        frame["admission_wait_ms"] = (frame["load_submit_ps"] - arrival) / PS_PER_MS
        frame["av1_service_ms"] = (frame["complete_ps"] - frame["reader_begin_ps"]) / PS_PER_MS
        frame["deadline_ps"] = arrival + playout_ps if playout_ps else None
        frame["lateness_ms"] = max(0, completion - frame["deadline_ps"]) / PS_PER_MS if playout_ps else None
    if offset != len(output):
        raise ValueError(f"Stream {stream} trace lengths differ from exactly fenced capture")

    completions = [frame["output_retire_ps"] for frame in frames]
    av1_starts = [frame["reader_begin_ps"] for frame in frames]
    if any(b <= a for a, b in zip(completions, completions[1:])):
        raise ValueError(f"Out-of-order completion on stream {stream}")
    stats = events[f"owners_{stream}"]
    if stats["ddr_read_beats"] != sum(frame["packet_r"] + frame["hd_reader_r"] + frame["d2h_r"]
                                     for frame in frames):
        raise ValueError("Read service counter differs from accepted recipient beats")
    if stats["ddr_write_beats"] != sum(frame["load_b"] + frame["hd_aw"] + frame["output_aw"]
                                      for frame in frames):
        raise ValueError("Write service counter differs from committed writer beats")
    return {"frames": frames, "capture": verified, "trace_owners": stats,
            "unique_pictures": len({frame["output_sha256"] for frame in frames}),
            "latency_max_ms": max(frame["completion_latency_ms"] for frame in frames),
            "late_frames": sum(frame["lateness_ms"] > 0 for frame in frames) if playout_ps else None,
            "maximum_lateness_ms": max(frame["lateness_ms"] for frame in frames) if playout_ps else None,
            "peak_pre_admission": peak_balance(arrivals, [frame["load_submit_ps"] for frame in frames]),
            "peak_unfinished": peak_balance(arrivals, completions),
            "completion_gaps_ms": [(b - a) / PS_PER_MS for a, b in zip(completions, completions[1:])],
            "observed_av1_start_intervals_ms": [(b - a) / PS_PER_MS for a, b in zip(av1_starts, av1_starts[1:])],
            "inter_completion_fps": (PICTURES - 1) * PS_PER_SECOND / (completions[-1] - completions[0])}


def overlap_time(a, b, start, end):
    overlap = 0
    timeline = sorted((frame[field], stream, direction) for stream, frames in enumerate((a, b))
                      for frame in frames for field, direction in ((start, 1), (end, -1)))
    previous = timeline[0][0]
    active = [0, 0]
    for time, stream, direction in timeline:
        if all(active):
            overlap += time - previous
        active[stream] += direction
        previous = time
    return overlap / PS_PER_MS


def run_case(out, case, binary, fixtures, verifier, period, playout_ms):
    fps, stagger, stall_ms, stall_length_ms = (CASES | OPTIONAL_CASES)[case]
    arrivals = schedule(fps, stagger)
    stall_start, stall_length = stall_ms * PS_PER_MS, stall_length_ms * PS_PER_MS
    out.mkdir()
    release_table = out / "arrivals.ps"
    release_table.write_text("".join(" ".join(map(str, stream)) + "\n" for stream in arrivals))
    command = [binary, *fixtures[0][:2], out / "capture-0.obu", *fixtures[1][:2], out / "capture-1.obu",
               release_table, stall_start, stall_length]
    command = list(map(str, command))
    save_json(out / "command.json", command)
    trace = out / "trace.log"
    with trace.open("wb") as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=900)
    if result.returncode:
        raise RuntimeError(f"{case} failed, see {trace}")

    events = parse_trace(trace)
    streams = [analyze_stream(out, events, stream, fixture, verifier, arrivals[stream],
                              playout_ms * PS_PER_MS if fps else None)
               for stream, fixture in enumerate(fixtures)]
    a, b = (stream["frames"] for stream in streams)
    finishes = [frame["output_retire_ps"] for frame in a + b]
    elapsed = max(finishes) - WARMUP_PS
    aggregate = {"arrival_to_last_fence_ms": elapsed / PS_PER_MS,
                 "arrival_to_last_fence_fps": len(finishes) * PS_PER_SECOND / elapsed,
                 "sum_stream_inter_completion_fps": sum(stream["inter_completion_fps"] for stream in streams),
                 "simultaneous_backend_active_ms": overlap_time(a, b, "load_submit_ps", "output_retire_ps"),
                 "simultaneous_av1_active_ms": overlap_time(a, b, "reader_begin_ps", "complete_ps"),
                 "total_late_frames": sum(stream["late_frames"] for stream in streams) if fps else None}
    if aggregate["simultaneous_backend_active_ms"] <= 0:
        raise ValueError("The two RTL models never had simultaneous outstanding work")
    if streams[0]["capture"]["sha256"] == streams[1]["capture"]["sha256"]:
        raise ValueError("Identical outputs do not test independent streams")

    if stall_length:
        aggregate["a_fences_during_b_stall"] = [frame["frame"] for frame in a
                                                if stall_start <= frame["output_retire_ps"] < stall_start + stall_length]
        if not aggregate["a_fences_during_b_stall"] or not events["owners_1"]["ddr_eligible_during_stall"]:
            raise ValueError("The stall experiment did not overlap a blocked B and A progress")

    result = {"case": case, "frames_per_stream": PICTURES,
              "model": "Two RTL engines and fixed-slot shared 256-bit DDR data service",
              "clock_mhz": {"memory": 200, "codec": 1_000_000 / period, "pld": 250},
              "read_delay_ns": 300, "write_response_delay_ns": 80,
              "target_fps_per_stream": fps or None, "staggered": stagger,
              "playout_offset_ms": playout_ms if fps else None,
              "stall_b_ms": [stall_ms, stall_ms + stall_length_ms] if stall_length else None,
              "stream_fixtures": ["original", "held-out"], "trace_sha256": digest(trace),
              "streams": streams, "aggregate": aggregate}
    save_json(out / "result.json", result)
    print(f"{out.name}: {aggregate['sum_stream_inter_completion_fps']:.2f} observed fps, "
          f"late frames {aggregate['total_late_frames']}", flush=True)
    return result


def check_stall_isolation(reference, stalled):
    a_reference, b_reference = (stream["frames"] for stream in reference["streams"])
    a_stall, b_stall = (stream["frames"] for stream in stalled["streams"])
    if a_reference != a_stall:
        raise ValueError("The B-only stall changed the A trace under fixed slots")
    if not any(delayed["output_retire_ps"] > original["output_retire_ps"]
               for original, delayed in zip(b_reference, b_stall, strict=True)):
        raise ValueError("The B-only stall did not delay any B output")
    return {"stream_a_trace_identical": True,
            "stream_b_fence_delay_ms": [(delayed["output_retire_ps"] - original["output_retire_ps"]) / PS_PER_MS
                                        for original, delayed in zip(b_reference, b_stall, strict=True)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--donor", type=Path, required=True)
    parser.add_argument("--period-ps", type=int, default=10000)
    parser.add_argument("--playout-ms", type=int, default=60)
    parser.add_argument("--case", choices=tuple(CASES | OPTIONAL_CASES), action="append")
    args = parser.parse_args()
    if args.period_ps < 5000 or args.period_ps % 2 or args.playout_ms < 1:
        parser.error("Use an even codec period of at least 5000 ps and a positive playout offset")
    out, build, donor = (value.resolve() for value in (args.output, args.build, args.donor))
    verifier = runpy.run_path(str(donor / "work/prores/dual-packet-slot-next/replay.py"))
    fixtures = [load_fixture(donor, verifier, name) for name in ("original", "held-out")]
    out.mkdir(parents=True)
    binary, build_hashes = build_simulator(build, out, args.period_ps)
    save_json(out / "inputs.json", {
        "build": str(build), **build_hashes, "ddr_model_sha256": digest(HERE / "ddr_model.hpp"),
        "driver_sha256": digest(HERE / "dual_driver.hpp"), "runner_sha256": digest(Path(__file__)),
        "fixtures": [{str(path): value for path, value in fixture[3].items()} for fixture in fixtures],
    })
    cases = list(dict.fromkeys(args.case or CASES))
    results = {case: run_case(out / case, case, binary, fixtures, verifier, args.period_ps, args.playout_ms)
               for case in cases}
    for fps in (30, 40):
        reference, stalled = f"{fps}-simultaneous", f"{fps}-stall-b"
        if {reference, stalled} <= results.keys():
            save_json(out / f"stall-isolation-{fps}.json", check_stall_isolation(results[reference], results[stalled]))
    save_json(out / "summary.json", {name: result["aggregate"] for name, result in results.items()})


if __name__ == "__main__":
    main()
