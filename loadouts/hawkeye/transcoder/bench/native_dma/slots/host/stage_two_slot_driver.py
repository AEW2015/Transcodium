#!/usr/bin/env python3
"""Stage the local opt-in two-slot kernel diagnostic without changing the baseline."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile


HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
BASE_SHA256 = "954e3f69af7bf2d4de18485e1e381659934e4bcbaa4e5bcda88bece76fe98949"
FIXTURE_SHA256 = "a96e949ecb908fabd52425cb6e715846e1e667cf0c1604da81784593854f3132"
SOURCES = ("hawkeye_paced_two_slot.c", "hawkeye_paced_two_slot.h", "hawkeye_paced_two_slot_linux.h")


def replace_once(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"unexpected baseline anchor {before!r}")
    return text.replace(before, after, 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    base = (BASE / "hawkeye_native_diag.c").read_bytes()
    firmware = args.firmware.read_bytes()
    if sha256(base).hexdigest() != BASE_SHA256 or sha256(firmware).hexdigest() != FIXTURE_SHA256:
        parser.error("baseline C or firmware hash differs from the reviewed source")
    source = replace_once(base.decode(), "static unsigned int paced_seconds;\n", """\
static unsigned int paced_seconds;
static bool paced_duplex;
module_param(paced_duplex, bool, 0444);
MODULE_PARM_DESC(paced_duplex, "Opt in to the two-slot Bank A paced diagnostic");
""")
    anchor = "static void clear_addresses(struct diagnostic *diag)"
    source = replace_once(source, anchor, '#include "hawkeye_paced_two_slot_linux.h"\n\n' + anchor)
    source = replace_once(source, "ret = run_paced_payload(diag, &fenced);", """\
ret = paced_duplex ? run_paced_duplex(diag, &fenced) :
			run_paced_payload(diag, &fenced);""")
    source = replace_once(source, "(!!paced_name != !!paced_seconds) || paced_seconds > PACED_MAX_SECONDS",
                          "(paced_duplex && !paced_name) || (!!paced_name != !!paced_seconds) ||\n"
                          "\t    paced_seconds > PACED_MAX_SECONDS")
    args.output.mkdir(parents=True)
    (args.output / "hawkeye_native_diag.c").write_text(source)
    for name in ("Makefile", "hawkeye_payload_abi.h"):
        copyfile(BASE / name, args.output / name)
    for name in SOURCES:
        copyfile(HERE / name, args.output / name)
    (args.output / "prores-av1-6.hwp").write_bytes(firmware)
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in sorted(args.output.iterdir())}
    receipt = {"mode": "local-source-overlay", "baseline_sha256": BASE_SHA256, "files": hashes}
    (args.output / "sources.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
