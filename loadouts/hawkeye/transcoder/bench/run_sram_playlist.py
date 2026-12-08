#!/usr/bin/env python3
"""Replay several fitted HawkEye routes under one volatile SRAM reservation."""

import argparse
import fcntl
import json
from pathlib import Path
import runpy
import subprocess
import time

from run_sram_campaign import (HERE, ROUTE_PROFILES, WAVE2_ROUTES, WIDE_PROFILES, WORKSPACE, bundle_geometry,
                               check_inputs, ensure_payload_idle, farm_counts, farm_preflight, mounted,
                               programmer_command, sha256, transport_decision, verify_restore, write_table)


def prepare(entries, output):
    if not entries:
        raise ValueError("The playlist is empty")
    wide = {"prores-av1-1440p": (1, 6), "prores-av1-uhd": (1, 6),
            **{name: (persona, count) for persona, (name, count) in WIDE_PROFILES.items()},
            **{f"{name}-1440p": (persona, count) for persona, (name, count) in WAVE2_ROUTES.items()}}
    profiles = {"prores-av1": (1, 6), **{name: (persona, count) for persona, (name, count) in ROUTE_PROFILES.items()},
                **wide}
    routes = {}
    table = []
    for item in entries:
        name = item["route"]
        if name in routes:
            raise ValueError(f"Repeated route {name}")
        persona, fixed_count = profiles[name]
        count = item.get("count", fixed_count)
        image = Path(item["image"]).resolve(strict=True)
        bundle = Path(item["bundle"]).resolve(strict=True)
        geometry = bundle_geometry(bundle)
        expected_geometry = {"uhd": (3840, 2160), "1440p": (2560, 1440)}.get(name.rsplit("-", 1)[-1], (1920, 1080))
        if geometry != expected_geometry:
            raise ValueError(f"Fixture geometry differs from the playlist route {name}")
        allowed = farm_counts(persona, geometry)
        transport = item.get("transport", "farm" if allowed else "jtag")
        if transport not in ("jtag", "farm"):
            raise ValueError(f"Invalid replay transport for {name}")
        if type(count) is not int or count <= 0 or (transport == "farm" and count not in allowed):
            raise ValueError(f"Invalid replay count for {name}")
        routes[name] = (persona, count, transport, geometry)
        rows = check_inputs(image, bundle, count, persona)
        directory = output / name
        directory.mkdir()
        cases = directory / "jtag-replay.tsv"
        write_table(cases, rows if transport == "jtag" or persona == 2 else rows[:1])
        table.append((mounted(image), sha256(image), name, persona, mounted(cases)))
    write_table(output / "playlist.tsv", table)
    return routes


def replay(entries, output):
    output.mkdir(parents=True)
    routes = prepare(entries, output)
    launcher = runpy.run_path(str(WORKSPACE / "jtag-isolated.py"))
    cable_lock = Path.home() / ".cache/quartus-jtag/arria10.lock"
    cable_lock.parent.mkdir(mode=0o700, exist_ok=True)
    with launcher["LEGACY_LOCK"].open("a") as shared, cable_lock.open("a") as cable:
        try:
            fcntl.flock(shared, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(cable, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("The shared bench or HawkEye cable is in use") from error
        ensure_payload_idle()
        command = programmer_command(launcher)
        farm_before = farm_preflight(output, "before")
        arguments = ["-t", mounted(HERE / "hawkeye_codec_campaign.tcl"), "playlist",
                     mounted(output), mounted(output / "playlist.tsv")]
        transcript = output / "campaign.log"
        with transcript.open("wb") as log, subprocess.Popen(
            [*command, *arguments], stdout=log, stderr=subprocess.STDOUT,
        ) as process:
            while process.poll() is None:
                for name, (persona, count, transport, geometry) in routes.items():
                    directory = output / name
                    if (directory / "codec-ready").exists() and not (directory / "transport-result.txt").exists():
                        print(f"HAWKEYE_PLAYLIST_TRANSPORT {name}", flush=True)
                        transport_decision(directory, count, persona, transport, geometry=geometry)
                time.sleep(0.2)
            result = process.returncode
        report = transcript.read_text()
        verify_restore(command, output, report, farm_before)
        for route in routes:
            marker = f"HAWKEYE_PLAYLIST_EXACT {route}"
            if marker in report.splitlines():
                print(marker, flush=True)
        if result:
            raise RuntimeError("One or more HawkEye playlist entries failed. See the full campaign transcript.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("playlist", type=Path, help="JSON array with route, image and bundle paths")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    replay(json.loads(args.playlist.read_text()), args.output.resolve())


if __name__ == "__main__":
    main()
