#!/usr/bin/env python3
"""Install the reviewed one-command HawkEye payload smoke as farm administrator."""

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import tempfile


DESTINATION = Path("/root/hawkeye-payload")
FIRMWARE_SUBDIR = Path("hawkeye-payload/1b7a6042dd915b73")
POLICY = Path("/etc/sudoers.d/hawkeye-payload-smoke")
KERNEL = "5.14.0-687.65.1.el9_8.x86_64"
FILES = {
    "hawkeye_native_diag.ko": "81bb20db1e6dd2c8bfd3afba44869ab40191600e413947f1d2b670d112b3e682",
    "farm_payload_smoke.py": "44540dc2dd53b0efe2fc239c8781ce602798bd1905419aced79f89d8516daa9c",
    "farm_bar0_smoke.py": "96feb96b9f09718f4e277106284c5f4d5a5ee2e9ee6f340db4c34f41db5592d8",
    "fixture.prores": "1b7a6042dd915b73772bbce2edba96109d86e62f62cc657025481eeea8dca4d6",
    "oracle.obu": "da0887c85858a6d8e0c2e5f9b43ad3fcc57838d0b29ca1c05b046b9a2f18538f",
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def directory(path, mode):
    path.mkdir(mode=mode, exist_ok=True)
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and info.st_gid == 0 and
            not info.st_mode & 0o022, f"unexpected existing directory {path}")


def read_stage(path, expected):
    with path.open("rb") as source:
        info = os.fstat(source.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_size <= 8 * 1024 * 1024,
                f"invalid staged source {path}")
        data = source.read()
    require(hashlib.sha256(data).hexdigest() == expected, f"staged artifact mismatch {path}")
    return data


def copy_pinned(path, data, mode):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode)
    except FileExistsError:
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_gid == 0 and
                stat.S_IMODE(info.st_mode) == mode and path.read_bytes() == data,
                f"installed artifact differs; resolve {path} before granting access")
    else:
        with os.fdopen(fd, "wb") as target:
            target.write(data)
            target.flush()
            os.fsync(target.fileno())


def grant(expiration, operator):
    require(not POLICY.exists(), f"an administrator has already installed {POLICY}")
    directory(POLICY.parent, 0o755)
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
    subprocess.run(["/usr/sbin/visudo", "-c", "-q"], check=True, env=env)
    with tempfile.TemporaryDirectory(prefix=".hawkeye-payload.", dir=POLICY.parent) as draft:
        file = Path(draft) / "policy"
        file.write_text(f'{operator} ALL=(root) NOTAFTER={expiration} NOPASSWD: '
                        f'/usr/bin/python3 -IB {DESTINATION}/farm_payload_smoke.py\n')
        file.chmod(0o440)
        subprocess.run(["/usr/sbin/visudo", "-cf", str(file)], check=True, env=env)
        os.link(file, POLICY)
        try:
            subprocess.run(["/usr/sbin/visudo", "-c", "-q"], check=True, env=env)
        except BaseException:
            POLICY.unlink()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("sof_sha256", help="hash from the reviewed fitted candidate and programming procedure")
    parser.add_argument("--operator", required=True, help="local account receiving the scoped bench grant")
    args = parser.parse_args()
    require(re.fullmatch(r"[a-z_][a-z0-9_-]*", args.operator), "expected a local account name")
    try:
        pwd.getpwnam(args.operator)
    except KeyError as error:
        raise RuntimeError("the requested local account does not exist") from error
    require(os.geteuid() == 0 and os.getegid() == 0, "run from an authenticated root session")
    require(os.uname().release == KERNEL, "running kernel does not match the reviewed module")
    require(re.fullmatch(r"[0-9a-f]{64}", args.sof_sha256), "expected a fitted SOF SHA-256")
    user_files = {name: read_stage(args.stage / name, digest) for name, digest in FILES.items()}
    require(not POLICY.exists(), f"an administrator has already installed {POLICY}")
    os.umask(0o022)
    directory(DESTINATION, 0o700)
    require(stat.S_IMODE(DESTINATION.stat().st_mode) == 0o700, "expected a private root installation")
    firmware_base = Path("/lib/firmware").resolve(strict=True)
    directory(firmware_base / FIRMWARE_SUBDIR.parent, 0o755)
    firmware = firmware_base / FIRMWARE_SUBDIR
    directory(firmware, 0o755)
    for name, data in user_files.items():
        if name in ("fixture.prores", "oracle.obu"):
            copy_pinned(firmware / name, data, 0o644)
        else:
            copy_pinned(DESTINATION / name, data, 0o600)
    build = {"sof_sha256": args.sof_sha256, "kernel_release": KERNEL}
    copy_pinned(DESTINATION / "build.json", (json.dumps(build, sort_keys=True) + "\n").encode(), 0o600)
    expiration = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%Y%m%d%H%M%SZ")
    grant(expiration, args.operator)
    print(f"HawkEye payload smoke root command installed for {args.operator} through {expiration} UTC")
    print(f"sudo -n /usr/bin/python3 -IB {DESTINATION}/farm_payload_smoke.py")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error)) from error
