#!/usr/bin/env python3
"""Carry the registered PCIe BAR read address through the native P2 design."""

from argparse import ArgumentParser
from dataclasses import replace as with_fields
from hashlib import sha256
import json
from pathlib import Path
import shlex
import shutil
import sys

from stage_leaf import replace, stage_read_address


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "hevc-native-replay"))
import replay


PARENT = replay.PROFILES["1080p-lease-address-v6-aw-link-residual-placement-rx29-valid"]
TOP = "hawkeye_prores_av1_fit.sv"
QSF = "hawkeye_prores_av1_fit.qsf"
TEMPLATE = QSF + ".in"
TRANSPORT = "prepared/native_dma/"
READ_PORT = ("    input logic [11:0] bar_address,\n",
             "    input logic [11:0] bar_address,\n    input logic [11:0] bar_read_address,\n")
READ_CASE = ("\n        case (bar_address)\n", "\n        case (bar_read_address)\n")
DOWNSTREAM_PORTS = (".bar_address, .bar_write, .bar_writedata, .bar_readdata",
                    ".bar_address, .bar_read_address, .bar_write, .bar_writedata, .bar_readdata")
EDITS = {
    "hawkeye_pcie_native_mailbox.sv": (
        ("    output wire [11:0] bar_address,\n",
         "    output wire [11:0] bar_address,\n    output wire [11:0] bar_read_address,\n"),
        (".mailbox_address(bar_address), .mailbox_write(bar_write),",
         ".mailbox_address(bar_address), .mailbox_read_address(bar_read_address), .mailbox_write(bar_write),"),
    ),
    TOP: (
        ("wire [11:0] bar_address;", "wire [11:0] bar_address, bar_read_address;"),
        DOWNSTREAM_PORTS,
        (".bar_address(bar_address),\n", ".bar_address(bar_address),\n        .bar_read_address(bar_read_address),\n"),
    ),
    "hawkeye_payload_fit.svh": (DOWNSTREAM_PORTS,),
    "codec_fit_jtag_mailbox.svh": (DOWNSTREAM_PORTS,),
    "rtl/support/hawkeye_pcie_mailbox.sv": (
        ("    input  logic [11:0] bar_address,\n",
         "    input  logic [11:0] bar_address,\n    input  logic [11:0] bar_read_address,\n"),
        READ_CASE,
    ),
    TRANSPORT + "hawkeye_payload_transport.sv": (
        READ_PORT,
        (".bar_address, .bar_write, .bar_writedata, .bar_readdata(h2c_bar)",
         ".bar_address, .bar_read_address, .bar_write, .bar_writedata, .bar_readdata(h2c_bar)"),
        (".bar_address, .bar_write, .bar_writedata, .bar_readdata(c2h_bar)",
         ".bar_address, .bar_read_address, .bar_write, .bar_writedata, .bar_readdata(c2h_bar)"),
    ),
    TRANSPORT + "hawkeye_dma_h2c_top.sv": (READ_PORT, DOWNSTREAM_PORTS),
    TRANSPORT + "hawkeye_dma_h2c_bar.sv": (
        READ_PORT, READ_CASE,
        ("bar_selected = bar_address >= ID && bar_address < 12'h480",
         "bar_selected = bar_read_address >= ID && bar_read_address < 12'h480"),
    ),
    TRANSPORT + "hawkeye_dma_c2h_top.sv": (
        READ_PORT, READ_CASE,
        ("bar_selected = bar_address >= ID && bar_address < 12'h500",
         "bar_selected = bar_read_address >= ID && bar_read_address < 12'h500"),
    ),
}


def edited_source(path, edits):
    source = path.read_text()
    for original, updated in edits:
        source = replace(source, original, updated)
    return source.encode()


def json_text(value):
    return json.dumps(value, indent=2, sort_keys=True) + "\n"


def stage(parent, output):
    recipe = replay.RECIPES / PARENT.recipe
    list(replay.project_arguments(parent, recipe, PARENT))
    original = json.loads((recipe / "manifest.json").read_text())
    files = original["source_files"]
    native_app = "hawkeye_native_dma_mailbox.sv"
    edited = {name: edited_source(parent / name, edits) for name, edits in EDITS.items()}
    edited[native_app] = stage_read_address((parent / native_app).read_text()).encode()
    replay.require(edited.keys() <= files.keys(), "BAR read edits differ from the pinned P2 file inventory")
    identity = {"predecessor": PARENT.base_id, "recipe_sha256": PARENT.recipe_sha256,
                "changed_sources": {name: sha256(data).hexdigest() for name, data in edited.items()}}
    base = sha256(json_text(identity).encode()).hexdigest()
    edited[TOP] = replace(edited[TOP].decode(), PARENT.base_id, base).encode()

    project, generated_recipe = output / "project", output / "recipe"
    project.mkdir(parents=True)
    generated_recipe.mkdir()
    common = json.loads((replay.RECIPES / "prores-hevc-1080p" / "manifest.json").read_text())
    if TEMPLATE in original.get("shared_files", {}):
        prepare = replay.run_path(str(replay.RECIPES / "prepare.py"))
        template = prepare["checked_sources"](recipe, original, common)[TEMPLATE]
    else:
        template = recipe / TEMPLATE
    for name, checksum in files.items():
        if name == TEMPLATE:
            shutil.copyfile(template, generated_recipe / TEMPLATE)
            continue
        target = project / name
        target.parent.mkdir(parents=True, exist_ok=True)
        data = edited[name] if name in edited else replay.checked(parent / name, checksum).read_bytes()
        target.write_bytes(data)
        files[name] = sha256(data).hexdigest()
    shutil.copyfile(parent / QSF, project / QSF)
    original.update(base_id=base, predecessor_base_id=PARENT.base_id, shared_files={}, shared_manifests={})
    manifest = generated_recipe / "manifest.json"
    manifest.write_text(json_text(original))
    metadata = {"base_id": base, "base_id_preimage": identity, "recipe_sha256": replay.digest(manifest),
                "qsf_sha256": replay.digest(project / QSF)}
    (output / "preparation.json").write_text(json_text(metadata))
    list(replay.project_arguments(project, generated_recipe, with_fields(PARENT, base_id=base,
                                      recipe_sha256=metadata["recipe_sha256"])))
    print(base)


def verify(staged, fixture, output, ffmpeg, verilator):
    prep = json.loads((staged / "preparation.json").read_text())
    profile = with_fields(PARENT, base_id=prep["base_id"], recipe_sha256=prep["recipe_sha256"])
    project, recipe = staged / "project", staged / "recipe"
    replay.checked(project / QSF, prep["qsf_sha256"])
    manifest, header, expected_capture = replay.fixture_data(fixture, profile)
    replay.run_model(project, output, fixture, recipe, header, profile, verilator, 1)
    result = replay.score(output / "run.log", output / "capture.obu", manifest, expected_capture, profile, ffmpeg,
                          compare_timestamps=False)
    result.update(base_id=profile.base_id, preparation_sha256=replay.digest(staged / "preparation.json"),
                  bfm_sha256={name: replay.digest(replay.HERE / "rtl" / name)
                              for name in (*replay.COMMON_BFM_FILES, profile.board_testbench)})
    (output / "result.json").write_text(json_text(result))
    print(json_text(result), end="")


def stage_fit(staged, workspace, output):
    prep = json.loads((staged / "preparation.json").read_text())
    project, recipe = staged / "project", staged / "recipe"
    profile = with_fields(PARENT, base_id=prep["base_id"], recipe_sha256=prep["recipe_sha256"])
    list(replay.project_arguments(project, recipe, profile))
    manifest = json.loads((recipe / "manifest.json").read_text())
    qsf = replay.checked(project / QSF, prep["qsf_sha256"]).read_text()
    quartus_prep = replay.run_path(str(replay.RECIPES / "prepare.py"))
    template = replay.checked(recipe / TEMPLATE, manifest["source_files"][TEMPLATE]).read_text()
    fit_lines, external = [], {}
    for original, prepared in zip(template.splitlines(), qsf.splitlines(), strict=True):
        token = quartus_prep["ASSET"].search(original)
        if token:
            asset = Path(shlex.split(prepared)[3]).resolve()
            spec = manifest["external_assets"][token[1]]
            replay.checked(asset, spec["sha256"])
            operand = original.replace(token[0], quartus_prep["tcl_path"](asset))
            replay.require(operand == prepared, f"the prepared Quartus operand differs for {token[1]}")
            mounted = Path("/workspace") / asset.relative_to(workspace)
            prepared = original.replace(token[0], quartus_prep["tcl_path"](mounted))
            external[str(mounted)] = spec["sha256"]
        else:
            replay.require(original == prepared, "the prepared Quartus options differ from the pinned project")
        fit_lines.append(prepared)
    output.mkdir(parents=True)
    sources = {name: checksum for name, checksum in manifest["source_files"].items() if name != TEMPLATE}
    for name, checksum in sources.items():
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(replay.checked(project / name, checksum), target)
    (output / QSF).write_text("\n".join(fit_lines) + "\n")
    sources[QSF] = replay.digest(output / QSF)
    evidence = {"expected_base_id": profile.base_id, "boot_persona_id": profile.persona,
                "model_preparation_sha256": replay.digest(staged / "preparation.json"),
                "direct_files": {**sources, **external}}
    (output / "preparation.json").write_text(json_text(evidence))


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("stage")
    prepare.add_argument("parent", type=Path)
    prepare.add_argument("output", type=Path)
    fit = commands.add_parser("fit-project")
    for name in ("staged", "workspace", "output"):
        fit.add_argument(name, type=Path)
    run = commands.add_parser("replay")
    for name in ("staged", "fixture", "output"):
        run.add_argument(name, type=Path)
    run.add_argument("--ffmpeg", default="ffmpeg")
    run.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.command == "stage":
        stage(args.parent.resolve(), args.output.resolve())
    elif args.command == "fit-project":
        stage_fit(args.staged.resolve(), args.workspace.resolve(), args.output.resolve())
    else:
        verify(args.staged.resolve(), args.fixture.resolve(), args.output.resolve(), args.ffmpeg, args.verilator)


if __name__ == "__main__":
    main()
