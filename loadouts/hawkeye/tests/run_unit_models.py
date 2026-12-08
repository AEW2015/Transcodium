#!/usr/bin/env python3
"""Run the HawkEye control, memory, native DMA and host regressions offline."""

import argparse
import json
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys


HERE = Path(__file__).resolve().parent
LOADOUT = HERE.parent
SOURCE = LOADOUT / "transcoder"
SHELL = SOURCE / "shell"
DMA = SOURCE / "bench/native_dma"
SLOTS = DMA / "slots"
HOST = SLOTS / "host"
FRAME = SOURCE / "hawkeye_frame_pkg.sv"
MEMORY = SHELL / "hawkeye_mem_pkg.sv"
SWITCH = SOURCE / "persona_switch.sv"
CDC = SHELL / "hawkeye_transaction_cdc.sv"
PR_LOADER = SHELL / "arria10_pr_loader.sv"
FIFO = LOADOUT / "quartus/prores-hevc-1080p/pcm-rtl/native_stream_async_fifo.sv"
EMIF = [MEMORY, *(SHELL / f"hawkeye_emif_{name}.sv" for name in ("bridge", "read_window", "command_mux", "batch"))]
UPLOAD = [DMA / f"hawkeye_dma_{name}.sv" for name in ("h2c", "h2c_bar", "h2c_top", "write_cdc")]
DOWNLOAD = [DMA / "hawkeye_dma_c2h.sv", DMA / "hawkeye_dma_c2h_top.sv"]
SLOT_CONTROL = [SLOTS / f"hawkeye_dma_slot_{name}.sv" for name in ("reservation", "cdc_channel", "control")]


def logged(command, path, cwd, env=None, timeout=90):
    with path.open("x") as log:
        try:
            subprocess.run(command, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT,
                           check=True, timeout=timeout)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            raise RuntimeError(f"{Path(command[0]).name} failed. See {path}") from error


def test(compile_args, run_args, output, bench, marker, sources, parameters=()):
    name = bench.stem
    binary = output / f"{name}.vvp"
    build_log = output / f"{name}.compile.log"
    run_log = output / f"{name}.log"
    logged([*compile_args, "-g2012", "-s", name, *parameters, "-o", str(binary),
            *map(str, sources), str(bench)], build_log, output)
    logged([*run_args, str(binary)], run_log, output)
    if marker not in run_log.read_text():
        raise RuntimeError(f"{name} produced no passing result. See {run_log}")
    print(f"PASS {name}", flush=True)


def check_flat_recipe_registry():
    recipes = LOADOUT / "quartus"
    available = {path.parent.name for path in recipes.glob("*/manifest.json")
                 if "source_files" in json.loads(path.read_text())}
    registered = runpy.run_path(str(recipes / "prepare.py"))["PROFILES"]
    if set(registered) != available or len(registered) != len(available):
        difference = sorted(available.symmetric_difference(registered))
        raise RuntimeError(f"The flat Quartus profile registry differs from the recipes. Difference {difference}")
    print(f"PASS {len(registered)} flat Quartus profiles registered", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for binaries and logs")
    parser.add_argument("--iverilog", default="iverilog")
    parser.add_argument("--vvp", default="vvp")
    parser.add_argument("--ivl", type=Path, help="Icarus library directory when using a relocated installation")
    parser.add_argument("--cc", default="cc")
    parser.add_argument("--verilator", default="verilator", help="Verilator for the optional PIO boundary model")
    parser.add_argument("--assets", type=Path, help="checked Quartus assets for the optional native timing regressions")
    parser.add_argument("--quality-ffmpeg", help="FFmpeg with libvmaf and AV1 decoders for output quality baselines")
    args = parser.parse_args()
    check_flat_recipe_registry()
    output = args.output.resolve()
    output.mkdir(parents=True)
    compiler, runtime = [args.iverilog], [args.vvp]
    if args.ivl:
        ivl = str(args.ivl.resolve(strict=True))
        compiler.extend(["-B", ivl])
        runtime.extend(["-M", ivl])

    cases = (
        (SOURCE / "persona_switch_tb.sv", "PERSONA_SWITCH: PASS", [SWITCH]),
        (SOURCE / "frame_gate_tb.sv", "FRAME_GATE: PASS", [FRAME, SWITCH, SOURCE / "frame_gate.sv"]),
        (SOURCE / "frame_gate_two_slots_tb.sv", "PASS two-slot admission", [FRAME, SOURCE / "frame_gate_two_slots.sv"]),
        (SHELL / "arria10_pr_loader_tb.sv", "HAWKEYE_ARRIA10_PR_LOADER_PASS",
         [CDC, PR_LOADER, SHELL / "hawkeye_pr_avmm_cdc.sv", SHELL / "arria10_pr_avmm_bfm.sv"]),
        (SHELL / "hawkeye_static_control_tb.sv", "HAWKEYE_STATIC_CONTROL_PASS",
         [FRAME, SWITCH, SOURCE / "frame_gate.sv", PR_LOADER, SHELL / "hawkeye_static_control.sv", SHELL / "arria10_pr_avmm_bfm.sv"]),
        (SHELL / "hawkeye_jtag_mailbox_tb.sv", "PASS JTAG request and response", [CDC, SHELL / "hawkeye_jtag_mailbox.sv"]),
        (SHELL / "hawkeye_emif_bridge_tb.sv", "HAWKEYE_EMIF_BRIDGE_PASS", [MEMORY, SHELL / "hawkeye_emif_bridge.sv"]),
        (SHELL / "hawkeye_emif_batch_tb.sv", "HAWKEYE_EMIF_BATCH_PASS", EMIF),
        (SHELL / "hawkeye_emif_read_window_tb.sv", "HAWKEYE_EMIF_READ_WINDOW_PASS", EMIF),
        (DMA / "hawkeye_dma_h2c_tb.sv", "HAWKEYE_H2C_PASS", [*EMIF, UPLOAD[0]]),
        (DMA / "hawkeye_dma_h2c_top_tb.sv", "HAWKEYE_H2C_BAR_CDC_PASS", [FRAME, *EMIF, FIFO, *UPLOAD]),
        (DMA / "hawkeye_dma_c2h_tb.sv", "HAWKEYE_C2H_PASS", [*EMIF, DOWNLOAD[0]]),
        (DMA / "hawkeye_dma_c2h_top_tb.sv", "HAWKEYE_C2H_BAR_CDC_PASS", [FRAME, MEMORY, CDC, *DOWNLOAD]),
        (DMA / "hawkeye_dma_ownership_tb.sv", "HAWKEYE_DMA_OWNERSHIP_PASS", [FRAME, CDC, DMA / "hawkeye_dma_ownership.sv"]),
        (SLOTS / "hawkeye_dma_bank_arbiter_tb.sv", "HAWKEYE_DMA_BANK_ARBITER_PASS", [MEMORY, SLOTS / "hawkeye_dma_bank_arbiter.sv"]),
        (SLOTS / "hawkeye_dma_slot_control_tb.sv", "HAWKEYE_DMA_SLOT_CDC_PASS", [FRAME, CDC, *SLOT_CONTROL]),
        (SLOTS / "hawkeye_dma_slot_reservation_tb.sv", "HAWKEYE_DMA_SLOT_RESERVATION_PASS",
         [FRAME, MEMORY, SLOT_CONTROL[0], UPLOAD[0], DOWNLOAD[0]]),
    )
    for bench, marker, sources in cases:
        test(compiler, runtime, output, bench, marker, sources)

    p2_directed = [sys.executable, "-B", str(HERE / "hevc-native-replay/directed/directed.py"),
                   str(output / "p2-v5-directed"), "--iverilog", args.iverilog, "--vvp", args.vvp]
    if args.ivl:
        p2_directed.extend(["--ivl", ivl])
    logged(p2_directed, output / "p2-v5-directed.log", output)
    print("PASS P2 PCIe link loss, DMA retirement and PIO offer tests", flush=True)

    host_binary = output / "paced-two-slot-host-test"
    logged([args.cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(host_binary),
            str(HOST / "hawkeye_paced_two_slot.c"), str(HOST / "hawkeye_paced_two_slot_test.c")],
           output / "paced-two-slot-host.compile.log", output)
    # The scheduler mock checks ownership and byte identity. Its inputs can be synthetic.
    packets = [bytes([index]) * (12 + index) for index in range(6)]
    oracles = [bytes([0x80 + index]) * (8 + index) for index in range(6)]
    host_fixture = output / "scheduler-fixture.hwp"
    schedule = output / "scheduler-trace.bin"
    host_fixture.write_bytes(struct.pack("<8s12I", b"HWPFX001", *map(len, packets + oracles)) +
                             b"".join(packet + oracle for packet, oracle in zip(packets, oracles, strict=True)))
    host_log = output / "paced-two-slot-host.log"
    logged([str(host_binary), str(host_fixture), str(schedule)], host_log, output)
    if "pictures=19200 " not in host_log.read_text():
        raise RuntimeError(f"Expected a full 19,200-picture host mock. See {host_log}")
    print("PASS paced host scheduler, 19,200 pictures", flush=True)
    logged([sys.executable, "-B", str(HOST / "test_farm_duplex_capture.py")], output / "farm-duplex-capture.log", output)
    print("PASS farm capture and restoration mocks", flush=True)

    if args.quality_ffmpeg:
        ffmpeg = shutil.which(args.quality_ffmpeg)
        if ffmpeg is None:
            parser.error("--quality-ffmpeg must name an executable on PATH or an executable file")
        for geometry in ("1080p", "uhd"):
            logged([sys.executable, "-B", str(HERE / "run_hevc_quality_baseline.py"),
                    "--ffmpeg", str(Path(ffmpeg).resolve()), "--geometry", geometry],
                   output / f"hevc-quality-{geometry}.json", output, timeout=300)
            print(f"PASS HEVC output quality baseline at {geometry}", flush=True)

    if args.assets:
        prepare = LOADOUT / "quartus/prepare.py"
        pio, hevc = output / "pio-offer", output / "hevc-phy-launch"
        read_head, tx_credits = output / "prores-read-head", output / "hevc-tx-credits"
        lease_address = output / "hevc-lease-address"
        p1_v2, p1_v3 = output / "prores-link-pio-v2", output / "prores-bar-write-id-v3"
        p1_v4 = output / "prores-readback-verify-v4"
        p1_v5 = output / "prores-write-admission-v5"
        p1_v6 = output / "prores-write-range-v6"
        for profile, destination in (
            ("prores-av1-1080p-native-pio-offer", pio),
            ("hevc-av1-1080p-native-phy-launch", hevc),
            ("prores-av1-1080p-native-read-head", read_head),
            ("hevc-av1-1080p-native-tx-credits", tx_credits),
            ("hevc-av1-1080p-native-lease-address", lease_address),
            ("prores-av1-1080p-native-link-pio-v2", p1_v2),
            ("prores-av1-1080p-native-bar-write-id-v3", p1_v3),
            ("prores-av1-1080p-native-readback-verify-v4", p1_v4),
            ("prores-av1-1080p-native-write-admission-v5", p1_v5),
            ("prores-av1-1080p-native-write-range-v6", p1_v6),
        ):
            logged([sys.executable, "-B", str(prepare), "--profile", profile,
                    str(args.assets.resolve(strict=True)), str(destination)], output / f"{profile}.prepare.log", output)
        timing = HERE / "native-timing"
        tool = Path(args.verilator)
        env = dict(os.environ)
        if tool.is_absolute():
            library = tool.parents[1] / "share/verilator"
            if library.is_dir():
                env.setdefault("VERILATOR_ROOT", str(library))
                env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
        pio_model = output / "pio-model"
        pio_log = output / "pio_read_capture_tb.log"
        logged([str(tool), "--binary", "--timing", "-Wno-fatal", "--top-module", "pio_read_capture_tb",
                "--Mdir", str(pio_model), str(pio / "rtl/support/hawkeye_mem_pkg.sv"),
                str(timing / "hawkeye_host_emif_port_previous.sv"), str(pio / "prepared/emif/hawkeye_host_emif_port.sv"),
                str(timing / "pio_read_capture_tb.sv")], output / "pio_read_capture_tb.compile.log", output, env)
        logged([str(pio_model / "Vpio_read_capture_tb")], pio_log, output)
        if "PIO_READ_CAPTURE_PASS" not in pio_log.read_text():
            raise RuntimeError(f"PIO capture comparison did not pass. See {pio_log}")
        print("PASS pio_read_capture_tb", flush=True)
        emif = hevc / "prepared/emif"
        exact_memory = hevc / "rtl/support/hawkeye_mem_pkg.sv"
        test(compiler, runtime, output, timing / "early_w_tb.sv", "EARLY_W_DRAIN_PASS early=1",
             [exact_memory, *(emif / path.name for path in EMIF[1:])], ("-Pearly_w_tb.EARLY=1",))
        test(compiler, runtime, output, timing / "launch_gate_tb.sv", "PHY_LAUNCH_PERMIT_PASS",
             [exact_memory, emif / "hawkeye_pr_read_buffer.sv", emif / "hawkeye_codec_emif.sv"])
        native_timing = output / "native-timing"
        native_timing.mkdir()
        test(compiler, runtime, native_timing, DMA / "hawkeye_dma_h2c_tb.sv", "HAWKEYE_H2C_PASS",
             [exact_memory, *(emif / path.name for path in EMIF[1:]),
              hevc / "prepared/native_dma/hawkeye_dma_h2c.sv"])
        tx_name = "prepared/native_dma/hawkeye_dma_native_tx.sv"
        reference_tx = native_timing / "original_native_tx.sv"
        reference_tx.write_text((hevc / tx_name).read_text().replace(
            "module hawkeye_dma_native_tx (", "module original_native_tx (", 1))
        test(compiler, runtime, native_timing, timing / "native_tx_equivalence_tb.sv", "NATIVE_TX_EQUIVALENT",
             [reference_tx, tx_credits / tx_name])
        test(compiler, runtime, native_timing, timing / "read_head_replace_tb.sv", "READ_HEAD_SAME_EDGE_REPLACE_PASS",
             [read_head / "rtl/support/hawkeye_mem_pkg.sv",
              read_head / "prepared/native_dma/hawkeye_dma_bank_arbiter.sv"])
        test(compiler, runtime, native_timing, SLOTS / "hawkeye_dma_bank_arbiter_tb.sv", "BANK_SPLIT_FULL_PASS",
             [p1_v3 / "rtl/support/hawkeye_mem_pkg.sv", p1_v3 / "prepared/native_dma/hawkeye_dma_bank_arbiter.sv"])
        bar_command = [sys.executable, "-B", str(HERE / "p1-bar-completion/run.py"),
                       str(p1_v2 / "hawkeye_native_dma_mailbox.sv"), str(p1_v3 / "hawkeye_native_dma_mailbox.sv"),
                       str(p1_v2 / "rtl/support/native_sg_writer.sv"), "--iverilog", args.iverilog, "--vvp", args.vvp]
        if args.ivl:
            bar_command.extend(["--ivl", ivl])
        logged(bar_command, native_timing / "p1-bar-completion.log", output)
        print("PASS p1_bar_completion", flush=True)
        readback_traces = []
        for project in (p1_v3, p1_v4, p1_v5, p1_v6):
            evidence = native_timing / project.name
            evidence.mkdir()
            batch = SHELL / "hawkeye_emif_batch_tb.sv"
            emif_sources = [project / "rtl/support/hawkeye_mem_pkg.sv",
                            *(project / "prepared/emif" / path.name for path in EMIF[1:])]
            test(compiler, runtime, evidence, batch, "HAWKEYE_EMIF_BATCH_PASS", emif_sources,
                 ("-DHAWKEYE_EMIF_VERIFY_TRACE",))
            readback_traces.append([row for row in (evidence / f"{batch.stem}.log").read_text().splitlines()
                                    if row.startswith("VERIFY_TRACE ")])
        baseline, *candidates = readback_traces
        if len(baseline) != 910 or any(candidate != baseline for candidate in candidates):
            raise RuntimeError("P1 DDR admission or readback differs. See the native timing traces")
        print("PASS P1 DDR admission and readback, 910 matching interface cycles", flush=True)
        coeff = "codec-rtl/prores_coefficients.sv"
        logged([sys.executable, "-B", str(HERE / "p1-native-replay/level_only.py"), str(p1_v4 / coeff),
                str(p1_v5 / coeff), "--verilator", args.verilator], native_timing / "p1-level-only.log", output)
        print("PASS P1 LEVEL decoder lookup and streaming behavior", flush=True)
        support = lease_address / "rtl/support"
        lease_dma = lease_address / "prepared/native_dma"
        test(compiler, runtime, native_timing, DMA / "hawkeye_dma_c2h_top_tb.sv", "HAWKEYE_C2H_BAR_CDC_PASS",
             [support / "hawkeye_frame_pkg.sv", support / "hawkeye_mem_pkg.sv",
              support / "hawkeye_transaction_cdc.sv", lease_dma / "hawkeye_dma_c2h.sv",
              lease_dma / "hawkeye_dma_c2h_top.sv"], ("-Phawkeye_dma_c2h_top_tb.CHECK_DEFERRED_CLEAR=1",))


if __name__ == "__main__":
    main()
