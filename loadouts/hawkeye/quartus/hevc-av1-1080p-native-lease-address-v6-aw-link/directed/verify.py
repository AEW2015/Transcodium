#!/usr/bin/env python3
"""Check cycle equality of the P2 AW and native transmit admission changes."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
BATCH = Path("prepared/emif/hawkeye_emif_batch.sv")
NATIVE = Path("prepared/native_dma")
TX = NATIVE / "hawkeye_dma_native_tx.sv"
TRANSPORT = NATIVE / "hawkeye_payload_transport.sv"
EMIF_SUPPORT = ("hawkeye_emif_read_window.sv", "hawkeye_emif_command_mux.sv", "hawkeye_emif_bridge.sv")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="prepared native P2 residual PCIe predecessor")
    parser.add_argument("candidate", type=Path, help="prepared native P2 AW and link candidate")
    parser.add_argument("output", type=Path, help="new test results directory")
    parser.add_argument("--iverilog", default="iverilog")
    parser.add_argument("--vvp", default="vvp")
    parser.add_argument("--iverilog-support", type=Path)
    args = parser.parse_args()
    cases = json.loads((HERE / "pins.json").read_bytes())
    for key, project in (("predecessor", args.control), ("candidate", args.candidate)):
        require(all(digest(project / name) == pin for name, pin in cases[key].items()), f"verified {key} RTL differs")
    args.output.mkdir(parents=True)
    ivl = [args.iverilog]
    if args.iverilog_support is not None:
        ivl += ["-B", str(args.iverilog_support)]
    ivl += ["-g2012"]

    def simulate(name, top, bench, sources, options=()):
        executable = args.output / f"{name}.vvp"
        with (args.output / f"{name}.compile.log").open("w") as log:
            subprocess.run(ivl + ["-s", top, *options, "-o", str(executable), str(bench), *map(str, sources)],
                           check=True, stdout=log, stderr=subprocess.STDOUT, timeout=65)
        observed = subprocess.check_output([args.vvp, str(executable)], stderr=subprocess.STDOUT, timeout=45)
        (args.output / f"{name}.run.log").write_bytes(observed)
        return observed

    totals = {}
    for name, expected in (("early-w", 333), ("readback-pipeline", 1556), ("product-readback-modes", 1524)):
        top = "early_w_tb" if name == "early-w" else "hawkeye_emif_batch_tb"
        parameters = ("-Pearly_w_tb.EARLY=1",) if name == "early-w" else ()
        output = []
        for tag, project in (("control", args.control), ("candidate", args.candidate)):
            sources = [project / BATCH, *(project / BATCH.parent / leaf for leaf in EMIF_SUPPORT)]
            output.append(simulate(f"{name}-{tag}", top, HERE / f"{name}.sv", sources, parameters))
        require(output[0] == output[1] and output[0].count(b"CYCLE ") == expected,
                f"{name} changed observable command, response or timing cycles")
        totals[name] = {"matching_cycles": expected, "log_sha256": sha256(output[0]).hexdigest()}
    prior = args.output / "reference_tx.sv"
    text = (args.control / TX).read_text()
    require(text.count("module hawkeye_dma_native_tx (") == 1, "unexpected original TX declaration")
    prior.write_text(text.replace("module hawkeye_dma_native_tx (", "module reference_tx (", 1))
    tx = simulate("link-priority", "tx_link_offer_tb", HERE / "tx_link_offer_tb.sv",
                  [prior, args.candidate / TX, args.candidate / "hawkeye_native_dma_mailbox.sv",
                   args.candidate / "rtl/support/native_sg_writer.sv"], ("-DHAWKEYE_DMA_SG",))
    require(b"P2_TX_LINK_EQ cycles=12265 " in tx, "P2 link or packet issue equivalence did not finish")
    totals["link-priority"] = {"matching_cycles": 12265, "log_sha256": sha256(tx).hexdigest()}
    receipt = args.output / "result.json"
    receipt.write_text(json.dumps(totals, indent=2) + "\n")
    print(f"All directed equivalence checks passed. {receipt}")


if __name__ == "__main__":
    main()
