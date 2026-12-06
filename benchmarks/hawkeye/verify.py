"""Recompute HawkEye ProRes RTL pacing results from the published frame traces."""

import csv
import json
from math import isclose
from pathlib import Path


HERE = Path(__file__).resolve().parent
FRAME_PS = 25_000_000_000


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_run(name, record, rows):
    count = record["pictures_per_stream"]
    ends = []
    for stream, offset in (("A", 0), ("B", FRAME_PS // 2)):
        frames = [row for row in rows if row["stream"] == stream]
        require([row["sequence"] for row in frames] == list(range(count)), f"{name}/{stream} sequence")
        done = []
        latency = []
        late = []
        maximum_backlog = 0
        for row in frames:
            start, end = row["arrival_ps"], row["completion_ps"]
            require(start == offset + row["sequence"] * FRAME_PS, f"{name}/{stream} arrival")
            require(row["deadline_ps"] == start + 2 * FRAME_PS, f"{name}/{stream} deadline")
            require(start <= row["admission_ps"] <= row["encoder_grant_ps"] <= row["publication_ps"] <= end,
                    f"{name}/{stream} stage order")
            require(row["output_bytes"] > 0 and (not done or end > done[-1]), f"{name}/{stream} output")
            maximum_backlog = max(maximum_backlog, 1 + sum(event > start for event in done))
            done.append(end)
            latency.append(end - start)
            if end > row["deadline_ps"]:
                late.append(row["sequence"])
        actual = {"late_pictures": len(late), "worst_latency_ps": max(latency),
                  "worst_gap_ps": max(b - a for a, b in zip(done, done[1:])), "peak_backlog": maximum_backlog}
        require(actual == record["per_stream"][stream], f"{name}/{stream} metrics differ: {actual}")
        print(f"{name}/{stream}: {count} pictures, {len(late)} late, worst latency {max(latency)/1e9:.3f} ms")
        ends.extend(done)
    fps = (len(ends) - 1) * 1e12 / (max(ends) - min(ends))
    require(isclose(fps, record["aggregate_first_to_last_fps"], rel_tol=1e-12), f"{name} completion cadence")
    if "aggregate_including_startup_fps" in record:
        rate = len(ends) * 1e12 / max(ends)
        require(isclose(rate, record["aggregate_including_startup_fps"], rel_tol=1e-12), f"{name} rate with startup")


def main():
    records = json.loads((HERE / "measurements.json").read_text())
    with (HERE / "paced.csv").open(newline="") as stream:
        rows = [{k: v if k in ("run", "stream") else int(v) for k, v in row.items()}
                for row in csv.DictReader(stream)]
    require({row["run"] for row in rows} == set(records["dual_stream"]), "unexpected or missing run")
    for name, record in records["dual_stream"].items():
        selection = [row for row in rows if row["run"] == name]
        require(len(selection) == 2 * record["pictures_per_stream"], f"{name} frame count")
        verify_run(name, record, selection)

    for stream in ("A", "B"):
        for backend in ("ordered-100-6", "ordered-125-6", "interleaved-125-6"):
            trial = records["dual_stream"][backend]
            baseline = records["dual_stream"]["ordered-125-6"]
            require(trial["obu_sha256"][stream] == baseline["obu_sha256"][stream], f"{backend} output")
            require(trial["decoded_i420_sha256"][stream] == baseline["decoded_i420_sha256"][stream],
                    f"{backend} decoder witness")
        prefix = [row for row in rows if row["run"] == "ordered-125-prefix30"
                  and row["stream"] == stream and row["sequence"] < 24]
        missed = sum(row["completion_ps"] > row["deadline_ps"] for row in prefix)
        require(missed == {"A": 2, "B": 15}[stream], f"ordered 24-picture prefix {stream}")
        print(f"ordered-125-prefix30/{stream}: {missed} late in first 24 pictures")

    for fixture, variants in records["single_stream"].items():
        require(variants["2"]["obu_sha256"] == variants["4"]["obu_sha256"], f"{fixture} captured bytes differ")
        require(variants["2"]["decoded_i420_sha256"] == variants["4"]["decoded_i420_sha256"],
                f"{fixture} decoded picture hashes differ")
        for workers, run in variants.items():
            stamps = run["fenced_release_ps"]
            require(len(stamps) == 6 and all(b > a for a, b in zip(stamps, stamps[1:])), f"{fixture} releases")
            worst = max(b - a for a, b in zip(stamps, stamps[1:]))
            require(worst == run["worst_gap_ps"], f"{fixture} {workers}-worker gap")
            print(f"{fixture}, {workers} workers: worst release gap {worst/1e9:.3f} ms")


if __name__ == "__main__":
    main()
