#!/usr/bin/env python3
"""Drive the synthesizable arbiter alongside four live original AU4 Verilator lanes."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from replay_au4_packed_reference import AVC, HERE, build, change, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, sparse_top
from replay_au4_shared_ddr import BOUNDS, BUS, INPUTS, RESULT as BFM_RESULT, VCL3_NAME, VCL4_NAME, baseline, replay
from stage_au4_shared_ddr import MONITOR, driver as host_driver, monitor, raster
from stage_au4_vcl4_l0_grid import ADMISSION, ENTROPY, entropy


ARBITER = "avc_uhd_packed_reference_arbiter4"
BRIDGE = "au4_shared_ddr_rtl_bridge.inc"
RESULT = "sony-b-au4-vcl1-vcl4-rtl-reference-arbiter.json"


def bus(source):
    start = source.index("    bool commit_memory() {")
    end = source.index("\npublic:", start)
    source = source[:start] + f'#include "{BRIDGE}"\n' + source[end:]
    source = change(source, "    unsigned offset = 0;\n};", "    unsigned offset = 0;\n    std::array<uint32_t, 8> data{};\n};")
    source = change(source, "    bool uses_shared() const { return shared; }",
                    """    bool uses_shared() const { return shared; }
    void set_reference(const std::vector<uint8_t>& pixels) {
        check(shared, "RTL fabric requires shared-mode replay");
        reference_surface = &pixels;
        initialize_arbiter();
    }""")
    return change(source, "            if (!live) break;",
                  """            if (!live) {
                check(!commit_memory(), "RTL publication retained a live slice");
                ++cycle;
                break;
            }""")


def driver(source):
    source = host_driver(source)
    source = change(source, '#include "Vsony_b_intra_tb.h"\n',
                    f'#include "Vsony_b_intra_tb.h"\n#include "V{ARBITER}.h"\n')
    source = change(source, """                dut.fetch_response_valid = decision.response;
                dut.eval();""", """                dut.fetch_response_valid = decision.response;
                if (decision.response)
                    for (unsigned word = 0; word < 8; ++word) dut.fetch_response_data[word] = decision.data[word];
                dut.eval();""")
    source = change(source, """            if (dut.fetch_response_valid) {
                const unsigned address = pending.front().address;""",
                    """            if (dut.fetch_response_valid && !active_fabric->uses_shared()) {
                const unsigned address = pending.front().address;""")
    return change(source, "    fabric.run();", "    fabric.set_reference(refs[0]);\n    fabric.run();")


def compile_arbiter(args, *, name=ARBITER, source=None):
    helper = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helper["resolve_tool"](args.verilator)
    env = helper["verilator_environment"](verilator)
    directory = args.output / "arbiter-obj"
    source = source if source is not None else HERE / f"{name}.sv"
    with (args.output / "arbiter-build.log").open("xb") as stream:
        subprocess.run([verilator, "--cc", "--build", "-j", "1", "--Wall", "--top-module", name, "--Mdir", directory,
                        source], stdout=stream, stderr=subprocess.STDOUT, env=env, check=True, timeout=120)
    library = directory / f"V{name}__ALL.a"
    require(library.is_file(), "Verilator did not emit the synthesizable arbiter archive")
    return directory, library


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "sparse_workers", "vcl4"):
        parser.add_argument(name, type=lambda argument: Path(argument).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    control, _, donor = verified_inputs(args)
    earlier_path, previous_path, bfm_path = (HERE / name for name in (VCL3_NAME, VCL4_NAME, BFM_RESULT))
    earlier, previous, last_bfm = (json.loads(path.read_text()) for path in (earlier_path, previous_path, bfm_path))
    for name, expected in INPUTS.items():
        require(digest(args.vcl4 / name) == expected, f"sealed original four-slice data changed at {name}")
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    require(all(digest(path) == previous["compiled_sources_sha256"][path.name] for path in workers), "sealed sparse reconstruction changed")
    args.output.mkdir(mode=0o700)
    header, bridge = (args.output / name for name in (BUS, BRIDGE))
    header.write_text(bus((HERE / BUS).read_text()))
    shutil.copyfile(HERE / BRIDGE, bridge)
    obj, library = compile_arbiter(args)
    model, compiled = build(args, control, donor, driver=driver, top=sparse_top, raster=raster,
                            extra_sources=(*workers, HERE / ADMISSION, header, bridge),
                            source_overrides=((ENTROPY, entropy), (MONITOR, monitor)),
                            verilator_options=("-CFLAGS", f"-I{obj}", "-LDFLAGS", str(library)))
    require(all(value == last_bfm["compiled_sources_sha256"][key] for key, value in compiled.items()
                if key not in {BUS, BRIDGE, "sony_b_intra_tb.cpp"}), "RTL arbiter integration changed the existing slice models")
    receipt = {"scope": "Original AU4 VCL1 through VCL4 with synthesizable shared reference arbiter and modeled memory service",
               "reference_arbiter_rtl_sha256": digest(HERE / f"{ARBITER}.sv"),
               "reference_arbiter_archive_sha256": digest(library), "prior_shared_bfm_receipt_sha256": digest(bfm_path),
               "rtl_publication_registration_cycles": 1, "compiled_sources_sha256": compiled, "results": {}}
    for label, ordered in (("zero-gaps", False), ("ordered-refills-with-syntax-stalls", True)):
        prior = previous["results"][label].copy()
        folder = args.vcl4 / label
        prior_log = folder / "model.log"
        require(digest(prior_log) == prior["verilator_log_sha256"], "sealed earlier Verilator trace changed")
        direct = (folder / "au4-raster-direct.log").read_bytes().splitlines(keepends=True)
        first = b"".join(line for line in direct if int(line.split()[0]) < BOUNDS[3])
        last = b"".join(line for line in direct if int(line.split()[0]) >= BOUNDS[3])
        require(sha256(first).hexdigest() == earlier["results"][label]["combined_direct_log_sha256"] and
                sha256(last).hexdigest() == prior["vcl4_direct_log_sha256"], "sealed spatial Direct records changed")
        prior["sorted_direct_records"] = sorted(line.rstrip(b"\n") for line in direct)
        name = f"rtl-arbiter-{label}"
        result = replay(args, model, name, ordered, True, prior, earlier["results"][label], baseline(prior_log), publication_delay=1)
        bfm = last_bfm["results"][f"independent-{label}"]
        require([row["address_order_signature"] for row in result["lanes"]] ==
                [row["address_order_signature"] for row in bfm["lanes"]], "RTL arbiter changed any lane's reference address order")
        receipt["results"][name] = result
        (args.output / RESULT).write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
