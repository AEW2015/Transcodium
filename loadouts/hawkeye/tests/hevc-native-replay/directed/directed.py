#!/usr/bin/env python3
"""Run directed P2 V5 tests from pinned public RTL without generated board IP."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from replay import PROFILES, checked

QUARTUS = Path(__file__).resolve().parents[3] / "quartus"
sys.path.insert(0, str(QUARTUS))
from prepare import RECIPE, checked_sources


HERE = Path(__file__).resolve().parent
NATIVE = "prepared/native_dma/"
EMIF = "prepared/emif/"
SUPPORT = "rtl/support/"


def sources(name):
    profile = PROFILES[name]
    recipe = QUARTUS / profile.recipe
    manifest = json.loads(checked(recipe / "manifest.json", profile.recipe_sha256).read_bytes())
    if manifest["base_id"] != profile.base_id:
        raise ValueError("recipe base ID differs")
    return checked_sources(recipe, manifest, json.loads((RECIPE / "manifest.json").read_bytes()))


def renamed(source, name, out):
    body = source.read_text()
    updated, matches = re.subn(r"(?m)^module " + re.escape(source.stem) + r"\b", f"module {name}", body)
    if matches != 1:
        raise ValueError(f"unexpected module declaration in {source.name}")
    dest = out / f"{name}.sv"
    dest.write_text(updated)
    return dest


def run(log, command):
    with log.open("x") as out:
        try:
            subprocess.run(command, stdout=out, stderr=subprocess.STDOUT, check=True, timeout=90)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            raise RuntimeError(f"{log}: {log.read_text()[-2000:]}") from error
    return log.read_text()


def executable(name):
    path = shutil.which(name)
    if path is None:
        raise ValueError(f"simulator executable unavailable: {name}")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for simulator outputs")
    parser.add_argument("--iverilog", default="iverilog")
    parser.add_argument("--vvp", default="vvp")
    parser.add_argument("--ivl", type=Path, help="Icarus runtime directory for a split installation")
    args = parser.parse_args()
    iv = executable(args.iverilog)
    vvp = executable(args.vvp)
    common_flags = ["-B", str(args.ivl), "-g2012"] if args.ivl else ["-g2012"]
    runtime_flags = ["-M", str(args.ivl)] if args.ivl else []
    baseline = sources("1080p-lease-address-v4")
    candidate = sources("1080p-lease-address-v5")
    out = args.output.resolve()
    out.mkdir(parents=True)
    old_tx = renamed(baseline[NATIVE + "hawkeye_dma_native_tx.sv"], "reference_tx", out)
    old_mailbox = renamed(baseline["hawkeye_native_dma_mailbox.sv"], "reference_mailbox", out)
    old_pio = renamed(baseline[EMIF + "hawkeye_host_emif_port.sv"], "hawkeye_host_emif_port_previous", out)
    old_h2c = renamed(baseline[NATIVE + "hawkeye_dma_h2c.sv"], "hawkeye_dma_h2c_previous", out)
    pkg = candidate[SUPPORT + "hawkeye_mem_pkg.sv"]
    suites = [("tx-link", "tx_link_offer_tb", "P2_TX_LINK_EQ ", ["-DHAWKEYE_DMA_SG"],
               [candidate[SUPPORT + "native_sg_writer.sv"], candidate["hawkeye_native_dma_mailbox.sv"],
                old_mailbox, candidate[NATIVE + "hawkeye_dma_native_tx.sv"], old_tx, HERE / "tx_link_offer_tb.sv"])]
    for mode in (0, 1):
        suites.append((f"pio-offer-{mode}", "pio_read_capture_tb", "PIO_V5_CYCLE_EXACT_PASS ",
                       [f"-Ppio_read_capture_tb.MODE={mode}"], [pkg, old_pio, candidate[EMIF + "hawkeye_host_emif_port.sv"],
                                                              HERE / "pio_offer_tb.sv"]))
    emif = [candidate[EMIF + name] for name in ("hawkeye_emif_command_mux.sv", "hawkeye_emif_read_window.sv",
                                               "hawkeye_emif_bridge.sv", "hawkeye_emif_batch.sv")]
    suites.append(("h2c-drop", "hawkeye_dma_h2c_tb", "H2C_V5_CYCLE_EXACT_PASS ", [],
                   [pkg, old_h2c, candidate[NATIVE + "hawkeye_dma_h2c.sv"], *emif, HERE / "h2c_drop_tb.sv"]))
    support = [candidate[SUPPORT + name] for name in ("hawkeye_frame_pkg.sv", "hawkeye_transaction_cdc.sv")]
    suites.append(("c2h-drop", "hawkeye_dma_c2h_top_tb", "P2_C2H_DROP_PASS ", [],
                   [pkg, *support, candidate[NATIVE + "hawkeye_dma_c2h.sv"], candidate[NATIVE + "hawkeye_dma_c2h_top.sv"],
                    HERE / "c2h_drop_tb.sv"]))
    for label, top, expected, flags, inputs in suites:
        image = out / f"{label}.vvp"
        run(out / f"{label}.compile.log", [iv, *common_flags, "-s", top, *flags, "-o", str(image), *map(str, inputs)])
        log = run(out / f"{label}.log", [vvp, *runtime_flags, str(image)])
        matches = [line for line in log.splitlines() if line.startswith(expected)]
        if len(matches) != 1:
            raise RuntimeError(f"{label} did not log exactly one result. See {out / (label + '.log')}")
        print(matches[0])


if __name__ == "__main__":
    main()
