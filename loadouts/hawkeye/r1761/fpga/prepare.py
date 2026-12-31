"""Validate the R1761 snapshot and optionally prepare a separate Quartus project."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
PROJECT = "hawkeye_prores_av1_fit"
PART = "10AX048E4F29E3SG"


def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit(f"Unexpected SHA-256 for {path}")


def sources():
    listed = {}
    for row in (ROOT / "SHA256SUMS").read_text().splitlines():
        digest, name = row.split("  ", 1)
        if Path(name).is_absolute() or ".." in Path(name).parts or name in listed:
            raise SystemExit(f"Bad manifest entry {name}")
        verify(ROOT / name, digest)
        listed[name] = digest
    external = json.loads((ROOT / "build.json").read_text())["external_files_sha256"]
    settings = (ROOT / f"{PROJECT}.qsf").read_text()
    refs = set(re.findall(r'-name \w+_FILE "([^"]+)"', settings))
    if refs - listed.keys() != external.keys():
        raise SystemExit("QSF references differ from the source and external inventories")
    for name in external:
        if name.endswith(".qip"):
            ip = "ip/" + Path(name).stem + ".ip"
            if ip not in listed:
                raise SystemExit(f"Missing IP definition {ip}")
            ET.parse(ROOT / ip)
    print(f"Verified {len(listed)} inputs and accounted for {len(refs)} QSF references")
    return listed, external


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="new build directory")
    parser.add_argument("--vendor", type=Path, help="directory with the two Altera synchronizers")
    args = parser.parse_args()
    if bool(args.out) != bool(args.vendor):
        parser.error("provide both --out and --vendor to generate IP")
    listed, external = sources()
    if not args.out:
        return
    for name, digest in external.items():
        if name.startswith("vendor/"):
            verify(args.vendor / Path(name).name, digest)
    out = args.out.resolve()
    out.mkdir(parents=True)
    for name in listed:
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, out / name)
    (out / "vendor").mkdir()
    for name, digest in external.items():
        target = out / name
        if name.startswith("vendor/"):
            shutil.copyfile(args.vendor / target.name, target)
        else:
            subprocess.run(["qsys-generate", target.stem + ".ip", "--synthesis=SYSTEM_VERILOG",
                            "--part=" + PART, "--bypass-quartus-project"], cwd=out / "ip", check=True)
        verify(target, digest)
    for name, digest in listed.items():
        verify(out / name, digest)
    print(f"Quartus project staged in {out}")


if __name__ == "__main__":
    main()
