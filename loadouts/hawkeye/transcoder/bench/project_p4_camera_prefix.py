"""Bind a native 60-picture P4 host group to a completed full-clip RTL replay."""

from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from prepare_prores_camera_input import digest


TESTS = Path(__file__).resolve().parents[2] / "tests/prores-lt-functional"
FRAMES = 135
PREFIX = 60
PERIOD_NS = 31_250_000


def require(condition, message):
    if not condition:
        raise ValueError(message)


def checked_points(model, trace):
    rows = [tuple(map(int, match)) for match in re.findall(
        r"^PCM_NATIVE_PACED sequence=(\d+) scheduled_release_ns=(\d+) .*?host_complete_ns=(\d+)$", trace, re.M)]
    require([row[0] for row in rows] == list(range(FRAMES)) and
            [[release, completion] for _, release, completion in rows] == model["release_and_completion_times_ns"] and
            trace.count(f"PCM_NATIVE_PACED_PASS frames={FRAMES} ") == 1,
            "the full P4 transcript must show every ordered completion and the final pass marker")
    timestamps = [tuple(map(int, match)) for match in re.findall(
        r"^PCM_NATIVE_CAMERA_TAG sequence=(\d+) pts=(-?\d+) dts=(-?\d+)$", trace, re.M)]
    require(timestamps == [(i, pts, dts) for i, (pts, dts, _) in enumerate(model["source_timestamps"])],
            "the full P4 replay completion tags differ from the camera timestamps")
    points = model["release_and_completion_times_ns"]
    require(all(right[0] - left[0] == PERIOD_NS and right[1] > left[1] for left, right in zip(points, points[1:])) and
            all(0 <= done - release <= 50_000_000 for release, done in points) and
            max(done - release for release, done in points) == model["worst_release_to_host_ns"] and
            (FRAMES - 1) * 1e9 / (points[-1][1] - points[0][1]) == model["fps_first_to_last"] > 30,
            "the full P4 clip must meet the exact 32 Hz release and completion cadence")
    return points[:PREFIX]


def project_full_model(source, prefix, preparation, model_path, ffmpeg, dec265):
    qualify = run_path(str(TESTS / "qualify_timing_candidate.py"))
    board = qualify["BOARD"]
    camera, route = qualify["camera_receipt"](SimpleNamespace(route="p4", packets=source, oracle=source, full_clip=True))
    full_proof = route["proof"]
    prep = json.loads(preparation.read_text())
    base = prep["expected_base_id"]
    paired = preparation.parent.parent / "model-project"
    model_prep = json.loads((paired / "preparation.json").read_text())
    verify = run_path(str(TESTS / "audit_timing.py"))["verify_sources"]
    qsf = "hawkeye_prores_av1_fit.qsf"
    ident = prep["base_id_preimage"]
    require(verify(preparation.parent, "p4") == verify(paired, "p4") == base == qualify["sha"](
                json.dumps(ident, sort_keys=True, separators=(",", ":")).encode()) and
            ident == model_prep["base_id_preimage"] and
            {name: pin for name, pin in prep["direct_files"].items() if name != qsf} ==
            {name: pin for name, pin in model_prep["direct_files"].items() if name != qsf},
            "the full P4 model and supplied preparation must belong to the same paired image")
    model_bytes = model_path.read_bytes()
    model = json.loads(model_bytes)
    fields = ("route", "physical_hardware", "frames", "distinct_source_pictures", "original_packet_sha256",
              "submitted_packet_sha256", "capture_sha256", "stock_decoder_i420_sha256", "source_clip_sha256",
              "source_fps", "source_time_base", "source_timestamps", "scaled_surface_sha256")
    require(all(model[key] == full_proof[key] for key in fields) and model["base_id"] == base and
            model["candidate_preparation_sha256"] == digest(paired / "preparation.json") and
            model["source_timestamps_verified_on_completion"] is True and model["release_hz"] == 32 and
            model["misses_50ms"] == 0, "the full model receipt does not bind the exact P4 camera replay")
    width = ident.get("result_read_burst_beats", 8)
    require(model.get("result_read_burst_beats", 8) == width, "the full model result read width differs from the paired deck")
    bench = board["checked"](board["P4_BENCH"], route["source_testbench_sha256"])
    route["proof"] = {**full_proof, "result_read_burst_beats": width}
    generated = board["p4_testbench_source"](bench.read_text(), camera, route).encode()
    require(digest(model_path.parent / "board_tb.sv") == model["model_testbench_sha256"] == qualify["sha"](generated),
            "the completed P4 testbench differs from the exact full-camera harness")
    trace_path = model_path.parent / "replay.log"
    trace = trace_path.read_bytes()
    points = checked_points(model, trace.decode())

    reference_file = TESTS / "p4-address/sixty-reference.json"
    reference = json.loads(reference_file.read_text())
    compiled_oracle = reference["hevc"]
    original = board["full_camera_scaler"]()
    expected_decoders = dict.fromkeys(("ffmpeg", "libde265"), compiled_oracle["decoded_i420_sha256"])
    full_packets = camera["source_packets"]
    all_oracles = route["encoded_oracles"]["frames"]
    require(prefix["persona_id"] == 4 and prefix["source_sha256"] == model["source_clip_sha256"] and
            prefix["time_base"] == model["source_time_base"] and prefix["i420_sha256"] == expected_decoders and
            prefix["scaled_surface_sha256"] == reference["capture_sha256"] == original["first_sixty_rtl_capture_sha256"] and
            len(prefix["frames"]) == reference["frames"] == PREFIX and compiled_oracle["frames"] == all_oracles[:PREFIX],
            "the native sixty-picture fixture differs from the pinned scaler and independent codec oracle")
    for index, (row, packet, hevc, timestamp) in enumerate(zip(
            prefix["frames"], full_packets[:PREFIX], all_oracles[:PREFIX], model["source_timestamps"][:PREFIX], strict=True)):
        require([row[key] for key in ("pts", "dts", "duration")] == timestamp and
                row["input_bytes"] == packet["bytes"] and row["input_sha256"] == packet["sha256"] and
                row["output_bytes"] == hevc["bytes"] and row["output_sha256"] == hevc["sha256"],
                f"the opening P4 fixture differs at original picture {index}")

    source_hash, capture_hash, prefix_hash = sha256(), sha256(), sha256()
    full_capture = model_path.parent / "capture.hevc"
    with TemporaryDirectory(prefix="hawkeye-p4-first-sixty-") as tmp:
        captured = Path(tmp) / "prefix.hevc"
        with full_capture.open("rb") as encoded, captured.open("wb") as selected:
            for index, (packet, hevc) in enumerate(zip(full_packets, all_oracles, strict=True)):
                payload = (source / f"frame-{index}.prores").read_bytes()
                output = encoded.read(hevc["bytes"])
                require(len(payload) == packet["bytes"] and sha256(payload).hexdigest() == packet["sha256"] and
                        len(output) == hevc["bytes"] and sha256(output).hexdigest() == hevc["sha256"],
                        f"original ProRes or captured HEVC AU differs at picture {index}")
                source_hash.update(payload)
                capture_hash.update(output)
                if index < PREFIX:
                    selected.write(output)
                    prefix_hash.update(output)
            require(not encoded.read(1), "the exact full P4 capture has trailing data")
        require(source_hash.hexdigest() == original["source_camera_packet_sha256"] and
                capture_hash.hexdigest() == model["capture_sha256"] and
                prefix_hash.hexdigest() == compiled_oracle["elementary_sha256"],
                "the full raw packet stream, captured HEVC, or opening group differs from the sealed evidence")
        board["check_decoders"](captured, "hevc", expected_decoders, ffmpeg, dec265)

    fps = (PREFIX - 1) * 1e9 / (points[-1][1] - points[0][1])
    require(fps > 30, "the opening sixty P4 completions fall below the modeled cadence target")
    prefix_model = {**model, "frames": PREFIX, "distinct_source_pictures": PREFIX, "fps_first_to_last": fps,
                    "release_and_completion_times_ns": points,
                    "worst_release_to_host_ns": max(done - release for release, done in points),
                    "original_packet_sha256": model["original_packet_sha256"][:PREFIX],
                    "submitted_packet_sha256": model["submitted_packet_sha256"][:PREFIX],
                    "source_timestamps": model["source_timestamps"][:PREFIX],
                    "capture_sha256": prefix_hash.hexdigest(), "stock_decoder_i420_sha256": expected_decoders}
    extents = [[packet["bytes"], packet["sha256"], hevc["bytes"], hevc["sha256"]]
               for packet, hevc in zip(full_packets, all_oracles, strict=True)]
    provenance = {"source_model_frame_count": FRAMES, "source_model_capture_sha256": capture_hash.hexdigest(),
                  "source_model_receipt_sha256": sha256(model_bytes).hexdigest(),
                  "source_model_trace_sha256": sha256(trace).hexdigest(), "source_packet_stream_sha256": source_hash.hexdigest(),
                  "source_model_extents_sha256": sha256(json.dumps(extents, separators=(",", ":")).encode()).hexdigest(),
                  "source_model_input_bytes": sum(row[0] for row in extents),
                  "source_model_output_bytes": sum(row[2] for row in extents),
                  "first_sixty_oracle_sha256": digest(reference_file), "prefix_model_fps": fps,
                  "prefix_model_worst_release_to_host_ns": prefix_model["worst_release_to_host_ns"]}
    return prefix_model, provenance
