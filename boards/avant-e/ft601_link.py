#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Report the FT601's negotiated Linux USB link without opening the device."""

import argparse
import json
from pathlib import Path


def attribute(path, name):
    try:
        return (path / name).read_text().strip()
    except FileNotFoundError:
        return None


def usb_child(port, name):
    link = port / name
    return link.resolve(strict=True) if link.exists() else None


def probe(sysfs):
    devices = [entry for entry in sysfs.iterdir()
               if attribute(entry, "idVendor") == "0403" and attribute(entry, "idProduct") == "601f"]
    if len(devices) != 1:
        raise ValueError(f"Expected one FT601 (0403:601f), found {len(devices)}")
    device = devices[0]
    address = int(attribute(device, "devnum"))
    if address < 1:
        raise ValueError("FT601 has no assigned USB address yet")
    ports = sorted(sysfs.glob("*/*-port*"))
    speed = int(attribute(device, "speed"))
    connected_port = next((port for port in ports if usb_child(port, "device") == device.resolve()), None)
    companion = usb_child(connected_port, "peer") if connected_port else None

    free_ports = []
    for port in ports:
        hub = port.resolve().parent.parent
        if not hub.name.startswith("usb") or int(attribute(hub, "speed")) < 5000:
            continue
        peer = usb_child(port, "peer")
        if peer and not usb_child(port, "device") and not usb_child(peer, "device"):
            free_ports.append({"superspeed_port": port.name, "companion_port": peer.name,
                               "root_hub_mbps": int(attribute(hub, "speed"))})

    return {"usb_path": device.name, "bus": int(attribute(device, "busnum")),
            "address": address, "negotiated_mbps": speed,
            "port": connected_port.name if connected_port else None,
            "companion_port": companion.name if companion else None,
            "free_root_port_pairs": free_ports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-superspeed", action="store_true", help="fail below 5000 Mb/s")
    args = parser.parse_args()
    try:
        report = probe(Path("/sys/bus/usb/devices"))
    except (OSError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))
    return int(args.require_superspeed and report["negotiated_mbps"] < 5000)


if __name__ == "__main__":
    raise SystemExit(main())
