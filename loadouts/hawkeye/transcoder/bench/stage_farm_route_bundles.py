#!/usr/bin/env python3
"""Prepare hash-pinned farm diagnostics and their exact sudo allowlist."""

import argparse
import json
from pathlib import Path
import shutil

from farm_bar0_smoke import digest, frame_paths, require
from run_sram_campaign import EXTRA_ROOT, ROUTE_PROFILES, ROUTE_ROOT, WIDE_PRORES_ROOT, WIDE_PRORES_ROUTES


INSTALL = r'''#!/usr/bin/bash
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077

readonly operator=${HAWKEYE_FARM_OPERATOR:?Set HAWKEYE_FARM_OPERATOR to the local bench account}
[[ "$operator" =~ ^[a-z_][a-z0-9_-]*$ ]]
getent passwd "$operator" >/dev/null
readonly destination=@ROUTE_ROOT@
readonly policy=/etc/sudoers.d/@ROOT_NAME@
test "$(id -u)" = 0
test ! -e "$destination"
test ! -L "$destination"
test ! -e "$policy"
test ! -L "$policy"
visudo -c -q

cd -- "$(dirname -- "$0")"
draft=$(mktemp -d /root/.hawkeye-bench-routes.XXXXXXXX)
rule=$(mktemp /etc/sudoers.d/.hawkeye-bench-routes.XXXXXXXX)
trap 'rm -rf -- "$draft"; rm -f -- "$rule"' EXIT

while read -r checksum path; do
    test -f "$path"
    test ! -L "$path"
    install -D -m 0700 -- "$path" "$draft/$path"
    printf '%s  %s\n' "$checksum" "$draft/$path" | sha256sum -c --strict --status
done <<'SHA256SUMS'
@HASHES@
SHA256SUMS

expires=$(date -u -d '+2 hours' +%Y%m%d%H%M%SZ)
printf '%s ALL=(root) NOTAFTER=%s NOPASSWD: %s\n' "$operator" "$expires" '@COMMANDS@' > "$rule"
chmod 0440 "$rule"
visudo -c -f "$rule"
mv -T -- "$draft" "$destination"
if ! ln -- "$rule" "$policy"; then
    mv -T -- "$destination" "$draft"
    exit 1
fi
if ! visudo -c -q; then
    rm -f -- "$policy"
    mv -T -- "$destination" "$draft"
    exit 1
fi
printf 'HawkEye route diagnostics installed through %s UTC.\n' "$expires"
'''


def stage(output, bundles, extra=False, wide_prores=False):
    base = EXTRA_ROOT if extra else ROUTE_ROOT
    profiles = [(persona, *info) for persona, info in ROUTE_PROFILES.items() if (persona >= 5) == extra]
    if wide_prores:
        base = WIDE_PRORES_ROOT
        profiles = [(1, name, 6) for name in WIDE_PRORES_ROUTES.values()]
    require(len(profiles) == len(bundles), "supply one bundle per required profile, in persona order")
    output.mkdir(parents=True)
    helper = output / "farm_bar0_smoke.py"
    shutil.copyfile(Path(__file__).with_name(helper.name), helper)
    copied = [helper]
    command = f"/usr/bin/python3 -IB {base}/{helper.name}"
    commands = []
    for (persona, name, count), bundle in zip(profiles, bundles, strict=True):
        meta = json.loads((bundle / "manifest.json").read_text())
        require(meta["persona_id"] == persona and len(meta["frames"]) == count, f"wrong bundle for {name}")
        if wide_prores:
            require(WIDE_PRORES_ROUTES.get(tuple(meta["output_size"])) == name, f"unexpected output geometry for {name}")
        paths = {"hawkeye-bar-replay": meta["bar_replay_sha256"]}
        for index, frame in enumerate(meta["frames"]):
            packet, oracle = frame_paths(bundle, persona, index)
            paths[packet.name] = frame["input_sha256"]
            paths[oracle.name] = frame["output_sha256"]
        paths["manifest.json"] = digest(bundle / "manifest.json")
        target = output / name
        target.mkdir()
        for filename, expected in paths.items():
            destination = target / filename
            shutil.copyfile(bundle / filename, destination)
            require(digest(destination) == expected, f"bundle hash failed for {name}/{filename}")
            copied.append(destination)
        commands.extend((f"{command} info {base}/{name}",
                         f"{command} smoke {base}/{name} --count {count}"))
    hashes = "\n".join(f"{digest(path)}  {path.relative_to(output)}" for path in copied)
    script = (INSTALL.replace("@HASHES@", hashes).replace("@COMMANDS@", ", ".join(commands))
              .replace("@ROUTE_ROOT@", base).replace("@ROOT_NAME@", Path(base).name))
    installer = output / "install_routes.sh"
    installer.write_text(script)
    installer.chmod(0o700)
    print(f"Prepared {len(copied)} pinned files and {len(commands)} exact commands in {installer}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("bundles", type=Path, nargs="+", help="verified bundles in persona order")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--extra", action="store_true", help="stage the five remaining routes")
    group.add_argument("--wide-prores", action="store_true", help="stage the 1440p and UHD ProRes-to-AV1 bundles")
    args = parser.parse_args()
    stage(args.output, args.bundles, args.extra, args.wide_prores)


if __name__ == "__main__":
    main()
