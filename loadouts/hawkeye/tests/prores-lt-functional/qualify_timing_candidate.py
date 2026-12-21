#!/usr/bin/env python3
"""Stage and replay the original-camera P1 and P4 timing candidates."""

from argparse import ArgumentParser
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
from shutil import copyfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace


HERE = Path(__file__).resolve().parent
BOARD = run_path(str(HERE / "board_top.py"))
RECEIPT = json.loads((HERE / "board.json").read_text())
PERSONAS = {"p1": 1, "p4": 4}
PROJECT = "hawkeye_prores_av1_fit"
QSF = f"{PROJECT}.qsf"
PACKED_READER = "codec-rtl/nv12_coding_unit_reader_window_avc4.sv"
PACKED_INSTANCE = "codec_region|codec|stage|source|reader|reader"
C2H_WIDTH_SOURCES = {"prepared/native_dma/hawkeye_dma_c2h.sv", "prepared/native_dma/hawkeye_c2h_burst_read_cdc.sv"}


def sha(data):
    return sha256(data).hexdigest()


def verified_control(control, route):
    receipt = RECEIPT["routes"][route]
    recipe = BOARD["QUARTUS"] / receipt["recipe"]
    manifest = json.loads((recipe / "manifest.json").read_text())
    profile = SimpleNamespace(recipe=receipt["recipe"], recipe_sha256=receipt["manifest_sha256"],
                              base_id=receipt["proof"]["base_id"], persona=PERSONAS[route])
    return manifest, list(BOARD["HELPER"]["project_arguments"](control, recipe, profile))


def replacement_source(control, route):
    if route == "p1":
        experiment = HERE / "p1-readback"
        make_candidate = run_path(str(experiment / "stage.py"))["make_candidate"]
        relative = "prepared/emif/hawkeye_emif_batch.sv"
        source = make_candidate((control / relative).read_bytes()).encode()
        receipt_key, identity_key = "candidate_batch_sha256", "candidate_emif_sha256"
    else:
        experiment = HERE / "p4-address"
        make_candidate = run_path(str(experiment / "stage.py"))["stage"]
        relative = PACKED_READER
        with TemporaryDirectory(prefix="hawkeye-p4-source-") as temporary:
            generated = Path(temporary) / "reader.sv"
            make_candidate(control / relative, generated)
            source = generated.read_bytes()
        receipt_key, identity_key = "prototype_reader_sha256", "p4_packed_registered_address_sha256"
    proof = json.loads((experiment / ("comparison.json" if route == "p1" else "packed-comparison.json")).read_text())
    if sha(source) != proof[receipt_key]:
        raise ValueError("the staged timing candidate differs from the directed RTL regression")
    return relative, source, identity_key


def source_identity(parent, source_key, source, qsf):
    preimage = {"parent": parent, source_key: sha(source), "quartus_qsf_sha256": sha(qsf.encode())}
    return sha(json.dumps(preimage, sort_keys=True, separators=(",", ":")).encode()), preimage


def stage(control, output, workspace, fit_workspace, route, *, seed=None, threads=None, aw_match_hip=False):
    if not fit_workspace.is_absolute():
        raise ValueError("the Quartus workspace path must be absolute")
    if aw_match_hip and route != "p1":
        raise ValueError("the registered AW and PCIe capture experiment is specific to P1")
    manifest, _ = verified_control(control, route)
    reference_id = manifest["base_id"]
    relative_source, source, identity_key = replacement_source(control, route)

    model_qsf = (control / QSF).read_text()
    if model_qsf.count(f"{workspace}/") != len(manifest["external_assets"]):
        raise ValueError("all checked project assets must be under the mounted workspace")
    fit_qsf = model_qsf.replace(f"{workspace}/", f"{fit_workspace}/")
    parent_id = reference_id
    if aw_match_hip:
        parent_id, _ = source_identity(reference_id, identity_key, source, fit_qsf)
        experiment = HERE / "p1-readback"
        helpers = run_path(str(experiment / "stage.py"))
        source = helpers["make_aw_candidate"](source).encode()
        proof = json.loads((experiment / "aw-match-model.json").read_text())
        if sha(source) != proof["candidate_sha256"]:
            raise ValueError("the registered AW candidate differs from the directed RTL regression")
        identity_key = "aw_match_sha256"
        fit_qsf = helpers["add_hip_capture_constraints"](fit_qsf)
    fit_threads = threads if threads is not None else 2 if route == "p4" else None
    for assignment, value in (("SEED", seed), ("NUM_PARALLEL_PROCESSORS", fit_threads)):
        if value is None:
            continue
        if value < 1:
            raise ValueError(f"Quartus {assignment} must be positive")
        prefix = f"set_global_assignment -name {assignment} "
        fit_qsf, count = re.subn(rf"^{prefix}\d+$", f"{prefix}{value}", fit_qsf, flags=re.M)
        if count != 1:
            raise ValueError(f"the control Quartus {assignment} assignment changed")
    base_id, preimage = source_identity(parent_id, identity_key, source, fit_qsf)
    top = f"{PROJECT}.sv"
    top_source = (control / top).read_text()
    if top_source.count(reference_id) != 1:
        raise ValueError("the control identity declaration changed")

    output.mkdir()
    for name, qsf in (("model-project", model_qsf), ("fit-project", fit_qsf)):
        project = output / name
        project.mkdir()
        for relative in manifest["source_files"]:
            if relative.endswith(".qsf.in"):
                continue
            target = project / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(control / relative, target)
        (project / relative_source).write_bytes(source)
        (project / top).write_text(top_source.replace(reference_id, base_id))
        (project / QSF).write_text(qsf)
        sources = {path.relative_to(project).as_posix(): sha(path.read_bytes())
                   for path in sorted(project.rglob("*")) if path.is_file()}
        report = {"expected_base_id": base_id, "predecessor_base_id": parent_id, "base_id_preimage": preimage}
        if route == "p4":
            report.update(boot_persona_id=4, minimum_configured_read_request_bytes=256)
        report.update(hardware_run=False, direct_files=sources, external_assets=manifest["external_assets"])
        (project / "preparation.json").write_text(json.dumps(report, indent=2) + "\n")
    print(base_id)


def checked_packed_reader(project, manifest):
    source_hash = manifest["base_id_preimage"].get("p4_packed_registered_address_sha256")
    if source_hash != manifest["direct_files"][PACKED_READER]:
        raise ValueError("P4 build identity must pin the active packed reader source")
    BOARD["checked"](project / PACKED_READER, source_hash)
    return source_hash


def verify_packed_elaboration(project, output):
    manifest = json.loads((project / "preparation.json").read_text())
    source_hash = checked_packed_reader(project, manifest)
    report_path = project / "output_files" / f"{PROJECT}.syn.rpt"
    report = report_path.read_bytes()
    module = Path(PACKED_READER).stem
    instance_row = f"Parameter Settings for User Entity {module} Instance: {PACKED_INSTANCE}"
    source_row = f'{PACKED_INSTANCE}|lines" is uninferred due to asynchronous read logic File: '
    if instance_row.encode() not in report or not any(
        line.startswith(b"    Info (276007): RAM logic") and source_row.encode() in line
        and f"/{PACKED_READER} Line:".encode() in line for line in report.splitlines()
    ):
        raise ValueError("Quartus did not report the staged packed reader as the active P4 instance")
    result = {"base_id": manifest["expected_base_id"], "source": PACKED_READER,
              "source_sha256": source_hash, "instance": PACKED_INSTANCE, "syn_report_sha256": sha(report)}
    with output.open("x") as stream:
        stream.write(json.dumps(result, indent=2) + "\n")
    print(output)


def camera_receipt(args):
    if args.route != "p4":
        raise ValueError("the distinct original-camera replay is specific to P4")
    packets = json.loads((args.packets / "input-manifest.json").read_text())
    oracles = json.loads((args.oracle / "result.json").read_text())
    count = 135 if args.full_clip else 60
    if (packets["source_sha256"] != RECEIPT["source_clip_sha256"] or packets["geometry"] != [3840, 2160] or
            oracles.get("physical_hardware") is not False or oracles["frames"] != count or
            len(packets["frames"]) != count or len(oracles["hevc"]["frames"]) != count):
        raise ValueError("the P4 replay requires the original camera packets and checked scaler oracles")
    sources = [{"bytes": row["input_bytes"], "sha256": row["input_sha256"]} for row in packets["frames"]]
    originals = [row["sha256"] for row in sources]
    if len(set(originals)) != count:
        raise ValueError("the P4 source campaign must contain distinct original packets")
    hevc = oracles["hevc"]
    original_route = RECEIPT["routes"]["p4"]
    original_tb = BOARD["checked"](BOARD["P4_BENCH"], original_route["source_testbench_sha256"])
    testbench = BOARD["expand_p4_testbench"](original_tb.read_text(), max(row["bytes"] for row in sources),
                                             max(row["bytes"] for row in hevc["frames"]), count,
                                             full_clip=args.full_clip)
    proof = {**original_route["proof"], "scope": "sixty consecutive original camera packets through the full P4 board model",
             "frames": count, "distinct_source_pictures": count, "original_packet_sha256": originals,
             "submitted_packet_sha256": originals, "capture_sha256": hevc["elementary_sha256"],
             "model_testbench_sha256": sha(testbench.encode()),
             "stock_decoder_i420_sha256": dict.fromkeys(("ffmpeg", "libde265"), hevc["decoded_i420_sha256"])}
    if args.full_clip:
        scaler = BOARD['full_camera_scaler']()
        timestamps = [[row[key] for key in ('pts', 'dts', 'duration')] for row in packets['frames']]
        if (scaler['source_clip_sha256'] != packets['source_sha256'] or scaler['source_timestamps'] != timestamps or
                scaler['source_fps'] != packets['frame_rate'] or scaler['source_time_base'] != packets['time_base'] or
                scaler['rtl_1080p_nv12_sha256'] != oracles['capture_sha256']):
            raise ValueError("P4 full-clip packet timestamps or scaler comparison differ from the sealed replay")
        proof.update(scope="full original 135-picture Blackmagic clip through the P4 board-top RTL simulation",
                     source_clip_sha256=packets['source_sha256'], source_fps=packets['frame_rate'],
                     source_time_base=packets['time_base'], source_timestamps=timestamps,
                     scaled_surface_sha256=oracles['capture_sha256'])
    route = {**original_route, "proof": proof, "encoded_oracles": hevc}
    return {**RECEIPT, "source_packets": sources}, route


def score_full_camera(ffmpeg, reference, proof, capture, output):
    scaler = BOARD['full_camera_scaler']()
    reference_hash = scaler['reference_1080p_nv12_sha256']
    if reference_hash != proof['scaled_surface_sha256']:
        raise ValueError("expected the original source comparison to match the verified FPGA scaler exactly")
    BOARD['checked'](reference, reference_hash)
    measure = run_path(str(HERE.parent / 'score_output_quality.py'))['measure']
    ffmpeg = BOARD['HELPER']['resolve_tool'](ffmpeg)
    with TemporaryDirectory(prefix='p4-full-quality-', dir=output) as scratch:
        planar = Path(scratch) / 'source-reference.i420'
        with planar.open('wb') as stream:
            for frame in BOARD['checked_planar_frames'](reference, proof['frames']):
                stream.write(frame)
        # Both independent decoders have already matched this exact raster.
        BOARD['checked'](planar, proof['stock_decoder_i420_sha256']['ffmpeg'])
        quality = measure(str(ffmpeg), '1080p', Fraction(proof['source_fps']), planar, planar,
                          capture.stat().st_size)
    (output / 'quality.json').write_text(json.dumps(quality, indent=2) + '\n')
    return {**proof, 'source_timestamps_verified_on_completion': True,
            'quality': {key: quality[key] for key in ('vmaf', 'vmaf_model', 'libvmaf_version',
                                                      'elementary_bits_per_second', 'frames')},
            'quality_receipt_sha256': sha((output / 'quality.json').read_bytes())}


def replay(args):
    prep = args.project / "preparation.json"
    manifest = json.loads(prep.read_text())
    for relative, digest in manifest["direct_files"].items():
        BOARD["checked"](args.project / relative, digest)
    _, inputs = verified_control(args.control, args.route)
    sources = [entry.replace(str(args.control), str(args.project)) for entry in inputs]
    if args.route == "p4":
        packed_hash = checked_packed_reader(args.project, manifest)

    def score(proof, trace, capture, ffmpeg, dec265):
        BOARD["checked"](capture, proof["capture_sha256"])
        log = trace.read_text()
        count = proof["frames"]
        if args.route == "p1":
            origin, = re.findall(r"^PRORES_DUPLEX_RELEASE_START ns=(\d+)$", log, re.M)
            done = re.findall(r"^PRORES_DUPLEX_NATIVE_EXACT sequence=(\d+) bytes=\d+ ns=(\d+)$", log, re.M)
            if [int(index) for index, _ in done] != list(range(count)):
                raise ValueError("P1 replay completed pictures out of order")
            points = [[int(origin) + i * BOARD["PERIOD_NS"], int(stamp)] for i, (_, stamp) in enumerate(done)]
            marker = f"HAWKEYE_PRORES_NATIVE_DUPLEX_EXACT frames={count} "
        else:
            rows = re.findall(r"^PCM_NATIVE_PACED sequence=(\d+) scheduled_release_ns=(\d+) "
                              r".*?host_complete_ns=(\d+)$", log, re.M)
            if [int(index) for index, _, _ in rows] != list(range(count)):
                raise ValueError("P4 replay completed pictures out of order")
            points = [[int(release), int(completion)] for _, release, completion in rows]
            marker = f"PCM_NATIVE_PACED_PASS frames={count} "
        if len(points) != count or marker not in log:
            raise ValueError("native candidate did not complete the exact ordered replay")
        for (last_release, last_completion), (release, completion) in zip(points, points[1:]):
            if release - last_release != BOARD["PERIOD_NS"] or completion <= last_completion:
                raise ValueError("native candidate release cadence or completion order changed")
        worst = max(completion - release for release, completion in points)
        fps = (len(points) - 1) * 1e9 / (points[-1][1] - points[0][1])
        if fps <= 30 or worst > 50_000_000 or any(completion < release for release, completion in points):
            raise ValueError("native candidate did not meet the 1080p simulation cadence and deadline")
        BOARD["check_decoders"](capture, BOARD["EXTENSIONS"][args.route],
                                proof["stock_decoder_i420_sha256"], ffmpeg, dec265)
        result = {**proof, "base_id": manifest["expected_base_id"], "fps_first_to_last": fps,
                  "worst_release_to_host_ns": worst, "release_and_completion_times_ns": points,
                  "candidate_preparation_sha256": sha(prep.read_bytes())}
        if args.route == "p4":
            registers = ("y_band_address", "uv_band_address", "uv_column_address")
            wrapper, reader = PACKED_INSTANCE.rsplit("|", 1)
            hierarchy = wrapper.replace("|", "__DOT__")
            headers = (args.output / "obj").glob("V*.h")
            names = {name for header in headers for name in re.findall(
                rf"\b\w*{hierarchy}__DOT__(\w+);", header.read_text())}
            # Verilator can merge the registered AR output with its wrapper signal.
            address_names = {f"{reader}__DOT__araddr", "reader_araddr"}
            if not {f"{reader}__DOT__{name}" for name in registers}.issubset(names) or names.isdisjoint(address_names):
                raise ValueError("the generated P4 board-top model did not elaborate the packed running address registers")
            result["elaborated_reader"] = {"source": PACKED_READER, "source_sha256": packed_hash,
                                           "instance": PACKED_INSTANCE, "address_registers": ("araddr", *registers)}
            if "result_read_burst_beats" in proof:
                row, = re.findall(r"^P4_MODEL_TRANSPORT h2c_full=(\d+) h2c_split=(\d+) c2h_reads=(\d+) "
                                  r"c2h_full=(\d+) c2h_beats=(\d+)$", log, re.M)
                fields = ("h2c_full", "h2c_split", "c2h_reads", "c2h_full", "c2h_beats")
                transport = dict(zip(fields, map(int, row), strict=True))
                once = sum((entry["bytes"] + 31) // 32 for entry in route["encoded_oracles"]["frames"])
                if not transport["c2h_full"] or transport["c2h_beats"] != once * count // proof["distinct_source_pictures"]:
                    raise ValueError("native candidate did not move every HEVC byte with the staged burst width")
                result["modeled_transport_counts"] = transport
        if args.full_clip:
            completed_tags = [tuple(map(int, row)) for row in re.findall(
                r'^PCM_NATIVE_CAMERA_TAG sequence=(\d+) pts=(-?\d+) dts=(-?\d+)$', log, re.M)]
            if completed_tags != [(index, pts, dts) for index, (pts, dts, _) in enumerate(proof['source_timestamps'])]:
                raise ValueError("P4 full-clip completion timestamps differ from the original camera timestamps")
            result = score_full_camera(ffmpeg, args.quality_reference, result, capture, args.output)
        return result

    args.lint = False
    receipt, route = camera_receipt(args) if args.sixty or args.full_clip else (RECEIPT, RECEIPT["routes"][args.route])
    single_pass = getattr(args, "single_pass_six", False)
    if single_pass:
        source = route["proof"]
        if args.route != "p4" or len(receipt["source_packets"]) != 6 or source["distinct_source_pictures"] != 6:
            raise ValueError("the single-pass replay requires the six original P4 camera packets")
        oracle = route["encoded_oracles"]
        route = {**route, "proof": {**source, "frames": 6,
                                    "submitted_packet_sha256": source["original_packet_sha256"],
                                    "capture_sha256": oracle["elementary_sha256"],
                                    "stock_decoder_i420_sha256": dict.fromkeys(("ffmpeg", "libde265"),
                                                                               oracle["decoded_i420_sha256"])}}
    preimage = manifest.get("base_id_preimage", {})
    if "result_read_burst_beats" in preimage:
        bound_sources = preimage["p4_c2h_width_source_sha256"]
        if (args.route != "p4" or preimage["result_read_burst_beats"] != 16 or bound_sources.keys() != C2H_WIDTH_SOURCES or
                any(manifest["direct_files"].get(path) != pin for path, pin in bound_sources.items()) or
                sha(json.dumps(preimage, sort_keys=True, separators=(",", ":")).encode()) != manifest["expected_base_id"]):
            raise ValueError("P4 result-read width is not bound to both staged RTL sources")
        route = {**route, "proof": {**route["proof"], "result_read_burst_beats": preimage["result_read_burst_beats"]}}
    if single_pass or "result_read_burst_beats" in preimage:
        original = BOARD["checked"](BOARD["P4_BENCH"], route["source_testbench_sha256"])
        source = BOARD["p4_testbench_source"](original.read_text(), receipt, route)
        route["proof"]["model_testbench_sha256"] = sha(source.encode())
    BOARD["run"](args, receipt, route, model_sources=sources, check_capture=score)
    print(args.output / "result.json")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("route", choices=PERSONAS)
    commands = parser.add_subparsers(dest="action", required=True)
    build = commands.add_parser("stage")
    for name in ("control", "output", "workspace"):
        build.add_argument(name, type=lambda value: Path(value).resolve())
    build.add_argument("--fit-workspace", type=Path, default=Path("/workspace"))
    build.add_argument("--seed", type=int)
    build.add_argument("--fit-threads", type=int)
    build.add_argument("--aw-match-hip", action="store_true",
                       help="stage the P1 registered AW comparator with the follow-up PCIe capture placement")
    test = commands.add_parser("replay")
    for name in ("control", "project", "packets", "oracle", "output"):
        test.add_argument(name, type=lambda value: Path(value).resolve())
    test.add_argument("--verilator", default="verilator")
    test.add_argument("--ffmpeg", default="ffmpeg")
    test.add_argument("--dec265", default="dec265")
    test.add_argument("--jobs", type=int, default=2)
    sizes = test.add_mutually_exclusive_group()
    sizes.add_argument("--single-pass-six", action="store_true", help="replay the six pinned P4 camera packets once")
    sizes.add_argument("--sixty", action="store_true", help="replay sixty distinct native P4 camera packets")
    sizes.add_argument("--full-clip", action="store_true", help="replay all 135 original P4 camera packets")
    test.add_argument("--quality-reference", type=lambda value: Path(value).resolve(),
                      help="independent original-source 1080p NV12 reference for the full-clip score")
    verify = commands.add_parser("verify-elaboration", help="check the active P4 packed reader in the Quartus synthesis report")
    verify.add_argument("project", type=lambda value: Path(value).resolve())
    verify.add_argument("output", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    if args.action == "stage":
        stage(args.control, args.output, args.workspace, args.fit_workspace, args.route,
              seed=args.seed, threads=args.fit_threads, aw_match_hip=args.aw_match_hip)
    elif args.action == "replay":
        if args.full_clip and args.quality_reference is None:
            parser.error("--full-clip requires --quality-reference")
        replay(args)
    elif args.route == "p4":
        verify_packed_elaboration(args.project, args.output)
    else:
        parser.error("verify-elaboration is specific to P4")


if __name__ == "__main__":
    main()
