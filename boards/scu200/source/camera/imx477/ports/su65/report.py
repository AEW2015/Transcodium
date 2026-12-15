"""Create a portable SCU200 report with per-frame VMAF plots and source links."""
import argparse
import hashlib
from html import escape
import json
from math import ceil
from pathlib import Path
from statistics import fmean

BASE = Path(__file__).resolve().parents[1]
RESULTS = BASE/"results"


def read(path):
    return json.loads(path.read_text())


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def ensure(value, message):
    if not value:
        raise ValueError(message)


def plot(values, caption):
    """A 0–100 axis across all clips keeps the high-motion loss visible."""
    n = len(values)
    points = " ".join(f"{i*960/(n-1):.2f},{200-2*v:.2f}" for i,v in enumerate(values))
    guides = "".join(f'<path d="M0 {y}H960" stroke="#d4dee8"/><text x="-10" y="{y+5}" '
                     f'text-anchor="end">{100-y//2}</text>' for y in (0,50,100,150,200))
    return f'''<details><summary>{escape(caption)} · {n:,} scores</summary>
    <svg role="img" aria-label="VMAF by frame from zero to 100" viewBox="-50 -18 1030 250">
    {guides}<polyline points="{points}" stroke="#006f77" fill="none" stroke-width="2"/>
    <text y="222">frame 1</text><text x="960" y="222" text-anchor="end">frame {n:,}</text></svg></details>'''


def resource_row(label, tag, route):
    usage = route["usage"]
    pct = route["budgets"]["SU65P"]["percent_used"]
    cells = ""
    for key in ("lut","ff","bram36","dsp"):
        cls = ' class="high"' if pct[key] > 85 else ""
        cells += f'<td{cls}>{usage[key]:,g}<br>{pct[key]:.2f}%</td>'
    slack = route["route"]
    return (f'<tr><th><a href="{tag}.json">{escape(label)}</a></th>{cells}'
            f'<td>{slack["setup_ns"]:+.3f} / {slack["hold_ns"]:+.3f}</td></tr>')


def measurement(tag, image, folder, name, label, replay):
    suffix = f"{tag}-{name}"
    scores = folder/name/"score" if replay or name == "quality1800" else folder/"score"
    score = read(scores/"summary.json")
    data = read(RESULTS/(suffix+".json"))
    values = [frame["metrics"]["vmaf"] for frame in read(scores/"vmaf.json")["frames"]]
    n = len(values)
    vid = folder/name/"camera-fpga-av1.ivf"
    expect = data["ivf_sha256"] if replay else data["sha256"][vid.name]
    ensure(digest(vid) == expect, f"IVF digest mismatch for {vid}")
    ensure(score["image_sha256"] == image == data["image_sha256"], f"image mismatch for {suffix}")
    ensure(score["frames"] == data["q80_headers"] == n, "frame counts differ")
    ensure(abs(fmean(values)-score["mean_vmaf"]) < 1e-5, "VMAF mean differs")
    p05 = sorted(values)[ceil(n*.05)-1]
    ensure(abs(p05-score["p05_vmaf"]) < 1e-5, "VMAF fifth percentile differs")
    if replay:
        ensure(data["libaom_dav1d_matches"] == n and score["av1_sha256"] == expect, "replay mismatch")
        fps = data["jobs_per_second"]
        start = f'{data["first_s"]*1000:.1f} ms'
        gap = data["longest_interval_s"]*1000
    else:
        ensure(data["ok"] and data["checked_frames"] == data["counters"]["decoded"] == n, "pair mismatch")
        view = folder/name/"prepared" if name == "quality1800" else folder/"quality"
        ensure(read(view/"manifest.json")["source_ivf_sha256"] == expect, "source mismatch")
        fps = data["sensor_fps"]
        start = "—"
        gap = data["strict_paired_acceptance"]["max_sensor_gap_ms"]
    key = tag if name == "short" else suffix
    ensure(read(RESULTS/f"{key}-vmaf.json") == score, "stale score copy")
    row = (f'<tr><th><a href="{suffix}.json">{escape(label)}</a></th><td>{n:,}</td><td>{fps:.3f}</td>'
           f'<td>{start}</td><td>{gap:.2f} ms</td><td><a href="{key}-vmaf.json">{fmean(values):.2f}</a></td>'
           f'<td>{p05:.2f}</td></tr>')
    return row, plot(values, label)


def render(boards, scenes=None, endurance=None):
    rows, tests, plots = [], [], []
    for code, folder in boards.items():
        tag = "su65-" + code
        replay = code in ("kr-replay", "kr-pair")
        label = {"rt": "Exact camera", "kr": "Adaptive camera",
                 "kr-replay": "Replay · 4 reads", "kr-pair": "Replay · 2 reads"}[code]
        route = read(RESULTS/f"{tag}.json")
        image = route["sha256"]["codec_shell.pdi"]
        ensure(route["route"]["passed"] and read(folder/"resources.json")["sha256"]["codec_shell.pdi"] == image,
               f"programming record mismatch at {folder}")
        rows.append(resource_row(label, tag, route))
        items = (("hd120", "J31"), ("hd11", "J31 motion"), ("hd1800", "J31 repeated")) if replay else (
                 ("quality1800" if (folder/"quality1800").exists() else "short", "RAW12 bars"),)
        for name, kind in items:
            if name == "hd1800" and not (folder/name).exists():
                continue
            row, chart = measurement(tag, image, folder, name, label+" · "+kind, replay)
            tests.append(row)
            plots.append(chart)

    extra = ""
    if scenes:
        image = read(RESULTS/"su65-kr-pair.json")["sha256"]["codec_shell.pdi"]
        ensure(read(scenes/"resources.json")["sha256"]["codec_shell.pdi"] == image, "wrong scene image")
        for name, title in (("scene229", "Motion source"), ("scene500a", "Recording A"), ("scene500b", "Recording B")):
            row, chart = measurement("su65-kr-pair", image, scenes, name, "Replay · 2 reads · "+title, True)
            tests.append(row)
            plots.append(chart)
        extra += ("<p>The 229-frame source includes the motion sample. The original sensor recording has seven "
                  "ID gaps. Recordings A and B each have 500 frames with no gaps in their saved source IDs. "
                  "Replay supplies each available picture once.</p>")
    if endurance:
        run = read(RESULTS/"su65-kr-long.json")
        ensure(run["image_sha256"] == read(RESULTS/"su65-kr.json")["sha256"]["codec_shell.pdi"], "wrong long image")
        ensure(run["ok"] and run["q80_headers"] == run["checked_frames"] == run["counters"]["decoded"],
               "endurance frame mismatch")
        ensure(digest(endurance/"long/camera-fpga-av1.ivf") == run["sha256"]["camera-fpga-av1.ivf"],
               "long sample digest mismatch")
        extra += (f'<p><a href="su65-kr-long.json">Adaptive RAW12 endurance</a> · '
                  f'{run["checked_frames"]:,} consecutive pairs · {run["sensor_fps"]:.3f} fps · '
                  f'{run["strict_paired_acceptance"]["elapsed_s"]:.2f} s. VMAF is from the one-minute '
                  'capture above.</p>')
    return '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>SCU200 | 1080p AV1 measurements</title><style>
body{background:#f4f7f9;color:#162f44;font:16px/1.5 system-ui,sans-serif;margin:3% auto;padding:0 4%;max-width:1120px}
h1,h2{line-height:1.2}h1{font-size:2.25rem}h2{margin:2em 0 .5em}
section,details{background:white;border:1px solid #d4dee8;border-radius:8px;overflow:auto;margin:.6em 0}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{border-bottom:1px solid #d4dee8;text-align:right;padding:.8em;white-space:nowrap}
th:first-child{text-align:left}thead{background:#153951;color:white}
a,summary{color:#006572}summary{cursor:pointer;font-weight:bold;padding:.9em}
.high{color:#962d16;background:#fff1df}svg{display:block;margin:auto;width:98%;min-width:540px}
</style><main><h1>SCU200 · 1080p AV1 at Q80</h1>
<p>All hardware runs used the SCU200 Rev B. The camera designs include the MIPI receiver, Bayer processing,
BT.709 conversion, LPDDR and PCIe. Generated RAW12 enters after the receiver. J31 SCL stayed low during sensor startup.</p>
<h2>Rate and picture quality</h2>
<section><table><thead><tr><th>SCU200 test</th><th>Frames</th><th>fps</th><th>First result</th><th>Max gap</th>
<th>Mean VMAF</th><th>p05</th></tr></thead><tbody>''' + "".join(tests) + '''</tbody></table></section>
<p>Bars use FPGA timestamps. Replay uses elapsed time from submission through the last completion,
including startup. Max gap excludes startup. The longer replay cycles 120 decoded J31 frames forward and backward.
The motion clip comes from a second recording. These are separate images and workloads.</p>''' + extra + '''
<h2>VMAF by frame</h2><p>Expand a run to inspect its 1920×1080 crop, scored with vmaf_v0.6.1.</p>''' + "".join(plots) + '''
<h2>SU65P resource comparison</h2><section><table><thead><tr><th>Routed image</th><th>LUT</th><th>Registers</th>
<th>BRAM36</th><th>DSP</th><th>Setup / hold (ns)</th></tr></thead><tbody>''' + "".join(rows) + '''
</tbody></table></section><p>Percentages divide SCU200 usage by SU65P capacity. Amber cells exceed 85%.
All images use zero UltraRAM. Timing applies to the SCU200. The SU65P has no measured placement or routing result.</p>
<p>Camera counters for DMA drops and raw overflow are unavailable. The adaptive encoder can lose substantial detail
during fast motion and its first frame can miss 33.33 ms. <a href="../su65/README.md">Test notes and reproduction</a></p></main></html>'''


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("rt", "kr", "kr-replay", "kr-pair"):
        parser.add_argument("--"+key, type=Path, dest=key)
    parser.add_argument("--scenes", type=Path)
    parser.add_argument("--endurance", type=Path)
    args = parser.parse_args()
    scenes, endurance = args.scenes, args.endurance
    del args.scenes, args.endurance
    boards = {key: path for key, path in vars(args).items() if path}
    if not boards:
        parser.error("Specify the matching SCU200 bench directories")
    (RESULTS/"su65-report.html").write_text(render(boards, scenes, endurance))
