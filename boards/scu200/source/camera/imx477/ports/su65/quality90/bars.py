"""Check interior color plateaus from the IMX477's own RAW12 bar generator."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"fixtures"))
from check import FFMPEG, RAW, capture, require, sha


def color(r, g, b):
    # RAW12 solid on/off levels, black subtraction, camera gain and BT.709.
    def channel(on, gain):
        return min(255, (((4095 - 256) >> 4)*gain + 32) >> 6) if on else 0
    r,g,b = channel(r,67), channel(g,64), channel(b,179)
    return (16+(47*r + 157*g + 16*b+128)//256,
            128+(-26*r - 86*g + 112*b+128)//256,
            128+(112*r - 102*g - 10*b+128)//256)


def validate(folder):
    manifest = folder/"manifest.json"
    meta = json.loads(manifest.read_text())
    report = capture(manifest, FFMPEG)
    require(meta["schema_version"] == 2 and meta["capture_clock"] == "sensor", "need saved camera pairs")
    n = len(meta["frames"])
    require(n >= 2 and meta["counters"]["decoded"] == n and report["q80_headers"] == n,
            "incomplete decode or Q80 header check")
    for name in ("capture_drops","pairing_drops","sensor_id_gaps"):
        require(meta["counters"][name] == 0, name)
    events = [json.loads(line) for line in (folder/"pairs.jsonl").read_text().splitlines()]
    require(len(events)==n+1, "wrong number of events")
    header = (folder.parent/"bars-sensor.log").read_text()
    require("Exiting Vivado" in header and "ERROR:" not in header, "missing bar command log")
    # The 2028-pixel two-lane mode exposes four plateaus. Keep 64 samples
    # clear of nominal 480-pixel boundaries to exclude the transition taps.
    labels = ["white","yellow","cyan","green"]
    expected = [color(i<2, True, i%2==0) for i in range(4)]
    with (folder/meta["reference_path"]).open("rb") as src:
        first = src.read(RAW)
        for i, (row,event) in enumerate(zip(meta["frames"],events)):
            raw = first if i==0 else src.read(RAW)
            require(event["raw_sha256"] == sha(raw) and raw == first, f"bar image changed at {i}")
            require(event["sensor_frame_id"] == row["frame_id"] == event["av1_frame_id"] ==
                    event["raw_frame_id"], f"pair mismatch at {i}")
    for p,(offset,pitch,height) in enumerate([(0,1920,1080),(2088960,960,540),(2611200,960,540)]):
        margin = pitch//30
        for i,target in enumerate(expected):
            start = offset+i*pitch//4+margin
            wanted = bytes([target[p]])*(pitch//4-2*margin)
            for y in range(height):
                addr = start + pitch*y
                require(first[addr:addr+len(wanted)] == wanted, f"unexpected {labels[i]} plane {p}, line {y}")
    logs = json.loads((folder.parent/"resources.json").read_text())
    return dict(source="IMX477 at J31, sensor register 0x0600 set to 2",
                image_sha256=logs["sha256"]["codec_shell.pdi"],
                expected_and_observed_y_cb_cr=dict(zip(labels,expected)), matched_frames=n,
                raw_frame_sha256=sha(first), excluded_margin_luma_pixels=64, **report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(validate(parser.parse_args().folder),indent=2))
