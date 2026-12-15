"""Add DC/H1/V1 shortcuts after the fast single-column entropy overlay."""
import argparse
from pathlib import Path
import subprocess


def apply(root):
    common = root.resolve(strict=True) / "rtl/common"
    patch = Path(__file__).resolve().with_name("low-ac.patch")
    args = ["patch", "--batch", "--forward", "--fuzz=0", "-p1", "-i", patch]
    subprocess.run(args + ["--dry-run"], cwd=common, check=True)
    subprocess.run(args, cwd=common, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    apply(parser.parse_args().root)
