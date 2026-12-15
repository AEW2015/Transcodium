"""Publish a portable J31 and i421 comparison from verified physical captures."""
import argparse
import csv
from html import escape
import json
from pathlib import Path
from statistics import fmean
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from report import RESULTS, digest, ensure, read, resource_row

LABELS = {
    "j31": "J31 live", "hd11": "Motion", "hd120": "J31 archive",
    "q90j31compact": "Compact input", "q90j31control": "Control input",
    "scene229": "Scene 229", "scene500a": "Scene 500 A",
    "scene500b": "Scene 500 B", "hd1800": "J31 repeated",
    "drift1800": "J31 first minute",
}


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2)+"\n")


def load(capture, label, target, prefix):
    root = capture/"measured"
    evidence = read(root/"verified.json")
    summary = read(root/"result.json")
    metrics = read(root/"score/summary.json")
    frames = read(root/"score/vmaf.json")["frames"]
    samples = [f["metrics"]["vmaf"] for f in frames]
    n = summary["frames"]
    image_hash = target["sha256"]["codec_shell.pdi"]
    ensure(target["route"]["passed"] and image_hash == summary["image_sha256"] ==
           evidence["image_sha256"] == metrics["image_sha256"], "unexpected hardware image")
    ensure(digest(capture/"manifest.json") == evidence["manifest_sha256"], "manifest changed")
    ensure(n == len(samples) == evidence["oracle_tiles_matched"] ==
           evidence["oracle_reconstructions_matched"] == evidence["q80_headers"] ==
           evidence["decoded"], "incomplete verification")
    ensure(abs(fmean(samples)-summary["mean_vmaf"])<1e-5, "incorrect mean")
    ensure(summary["reference_sha256"] == metrics["reference_sha256"] ==
           evidence["i420_sha256"], "different source")
    if prefix == "su65-g30":
        cadence = evidence["cadence"]
        ensure(cadence == summary["cadence"] and cadence["keyframe_indices"] == list(range(0,n,30))
               and cadence["ivf_sha256"] == evidence["ivf_sha256"] and cadence["packets"] == n,
               "missing or incorrect periodic keyframes")
    name = prefix+"-"+label
    write_json(RESULTS/(name+".json"), dict(result=summary, score=metrics, evidence=evidence,
                                           vmaf=samples))
    previous = RESULTS/("su65-kr-pair-"+label+"-vmaf.json")
    if previous.exists():
        old = read(previous)
        ensure(old["reference_sha256"] == metrics["reference_sha256"], "need identical replay inputs")
        summary["previous"] = old["mean_vmaf"]
    return dict(label=label, filename=name+".json", **summary), samples


def drift_panel(path, record):
    """Compare two hardware encodes over the exact same camera minute."""
    stats = read(path)
    live = record[0]
    match, = [row for row in record if row["label"] == "drift1800"]
    for source, run in [("matched_replay", match), ("live", live)]:
        for field in ("frames", "image_sha256", "reference_sha256"):
            ensure(stats[source][field] == run[field], "incorrect drift input")
    a,b = stats["control"], stats["matched_replay"]
    ensure(a["reference_sha256"] == b["reference_sha256"] and
           a["frames"] == b["frames"] == 1800, "drift test inputs differ")
    lines = []
    for source, color in [(a, "#b94925"), (b, "#08766e")]:
        values = source["y_db"]["by_frame"]
        ensure(len(values) == 1800 and all(20 <= x <= 50 for x in values), "PSNR plot range")
        points = " ".join(f"{i*900/1799:.1f},{(50-v)*6:.1f}" for i,v in enumerate(values))
        lines.append(f'<polyline fill="none" stroke="{color}" stroke-width="1.5" points="{points}"/>')
    guides = "".join(f'<path d="M0 {y}h900" stroke="#d0dadf"/><text x="-8" y="{y+4}" '
                     f'text-anchor="end">{50-y//6}</text>' for y in range(0,181,60))
    old,new = a["y_db"], b["y_db"]
    return f'''<h2>How keyframes prevented drift</h2>
<p>Both SCU200 encodes used the same 1,800 J31 inputs. With <b style="color:#b94925">only an initial keyframe</b>,
luma PSNR averaged {old["first_30_mean"]:.2f} dB in the first second and {old["last_30_mean"]:.2f} dB in the last.
With <b>a keyframe every 30 pictures</b> on replay, these averages were {new["first_30_mean"]:.2f}
and {new["last_30_mean"]:.2f} dB.</p>
<section><strong>Luma PSNR in dB</strong>
<svg style="display:block;width:100%" role="img" aria-label="Luma PSNR across the same minute with and without refresh"
viewBox="-36 -16 950 228">{guides}{''.join(lines)}
<text y="205">Frame 1</text><text x="900" y="205" text-anchor="end">Frame 1,800</text></svg>
<a href="su65-g30-color.json">PSNR by frame and color plane</a></section>'''


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("live", type=Path, help="live capture with measured/result.json")
    p.add_argument("replay", type=Path, nargs="+", help="measured replay directories")
    p.add_argument("--endurance", type=Path, help="verified long-run JSON")
    p.add_argument("--drift", type=Path, help="matched-source and fresh live color.py JSON")
    a = p.parse_args()
    html, rows, clips = [], [], []
    variants = {(Path(read(cap.parent/"resources.json")["image"]).parents[2]/"profile.txt")
                .read_text().split()[4] for cap in [a.live]+a.replay}
    variant, = variants
    prefix = {"quality90": "su65-q90", "quality90g30": "su65-g30"}[variant]
    for bench, tag, label in [(a.live.parent,prefix,"Live camera"),
                              (a.replay[0].parent,prefix+"-pcie","PCIe replay")]:
        route = read(bench/"resources.json")
        write_json(RESULTS/(tag+".json"), route)
        rows.append(resource_row(label,tag,route))
    for cap in [a.live]+a.replay:
        camera = cap == a.live
        tag = prefix if camera else prefix+"-pcie"
        label = "j31" if camera else cap.name
        r, scores = load(cap,label,read(RESULTS/(tag+".json")),prefix)
        ensure((r["source"]=="live J31")==camera, "mismatched workload")
        clips.append((r,scores))
    record = [r for r,_ in clips]
    write_json(RESULTS/(prefix+"-results.json"),record)
    with (RESULTS/(prefix+"-scores.csv")).open("w", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["source","zero_based_frame","vmaf"])
        for r,scores in clips:
            writer.writerows((r["label"],i,v) for i,v in enumerate(scores))
    live = record[0]
    ensure(live["raw_hashes"] == live["frames"] and
           all(live["counters"][k] == 0 for k in ("sensor_id_gaps", "pairing_drops", "capture_drops")),
           "incomplete camera pairs")
    drift = ""
    if a.drift:
        ensure(variant == "quality90g30", "drift report requires periodic refresh")
        drift = drift_panel(a.drift,record)
        write_json(RESULTS/(prefix+"-color.json"), read(a.drift))
    if variant == "quality90":
        drift = '<p><strong>Historical run.</strong> Image quality deteriorated over time despite the high VMAF. See the <a href="su65-g30.html">periodic keyframe measurements</a>.</p>'
    long_note = ""
    if a.endurance:
        check = read(a.endurance)
        ensure(check["image_sha256"] == live["image_sha256"] and check["source"] == "live J31"
               and check["observed_pass"] and check["elapsed_sensor_s"] >= 1200, "invalid endurance evidence")
        if variant == "quality90g30":
            cadence = read(a.endurance.with_name("long-cadence.json"))
            ensure(cadence["ivf_sha256"] == check["sha256"]["camera-fpga-av1.ivf"] and
                   cadence["packets"] == check["frames"] and cadence["variant"] == variant and
                   cadence["keyframe_indices"] == list(range(0,check["frames"],30)),
                   "wrong long-run bitstream or keyframe interval")
            check["cadence"] = cadence
        write_json(RESULTS/(prefix+"-endurance.json"), check)
        long_note = (f'<p>The separate <a href="{prefix}-endurance.json">20-minute camera run</a> '
                     f'delivered {check["frames"]:,} consecutive pairs at {check["sensor_fps"]:.3f} fps. '
                     'The endurance test retained hashes of the raw frames. Live VMAF covers the one-minute recording.</p>')
    for r,_ in clips:
        old = f'{r["previous"]:.2f}' if "previous" in r else "—"
        html.append(f'<tr><th><a href="{escape(r["filename"])}">{escape(LABELS.get(r["label"],r["label"]))}</a></th>'
                    f'<td>{r["frames"]:,}</td><td>{r["fps"]:.3f}</td><td>{old}</td>'
                    f'<td><b>{r["mean_vmaf"]:.2f}</b></td><td>{r["p05_vmaf"]:.2f}</td>'
                    f'<td>{r["min_vmaf"]:.2f}</td><td>{r["av1_mbps_nominal"]:.2f}</td></tr>')
    data = json.dumps([[LABELS.get(r["label"],r["label"]),v] for r,v in clips]).replace("<","\\u003c")
    page = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>SCU200 • J31 AV1 measurements</title>
<style>
body{margin:0;background:#f4f6f7;color:#14293b;font:16px/1.5 system-ui}
main{max-width:940px;margin:auto;padding:3vw}h1{font-size:clamp(28px,4vw,50px);line-height:1.12;margin:.4em 0}
h2{font-size:22px;margin:1.5em 0 .4em}a,b,strong{color:#066a63}header{letter-spacing:.1em;font-weight:650}
div{overflow:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;background:white}
td,th{padding:.65em .8em;text-align:right;white-space:nowrap;border-bottom:1px solid #dbe1e6}
th:first-child{text-align:left}thead{background:#1c3649;color:white}td.high{background:#ffe1d0}
section{background:white;border:1px solid #dbe1e6;padding:1em}select{font:inherit;padding:.25em}
canvas{width:100%;height:245px;display:block}output{display:block;font-variant-numeric:tabular-nums}
</style><main><header>SCU200 REV B &nbsp; / &nbsp; IMX477 &nbsp; / &nbsp; Q80 AV1</header>
""" + f"""<h1>Live J31 scored {live['mean_vmaf']:.2f} VMAF at {live['fps']:.3f} fps</h1>
<p>The FPGA delivered {live['frames']:,} consecutive raw and AV1 pairs. The paired host log has
zero capture drops, pairing drops and missing sensor IDs. DMA drops and RAW overflow counters are unavailable.
The live rate uses the camera timestamps. Replay uses elapsed host time including startup.</p>{long_note}
<h2>Visible 1920 × 1080 quality</h2><div><table><thead><tr><th>Input</th><th>Frames</th>
<th>fps</th><th>Old mean</th><th>Mean</th><th>p05</th><th>Min</th><th>Mb/s</th></tr></thead>
{''.join(html)}</table></div><p>The old mean is from adaptive encoding of identical saved pixels.
Bitrates assume 30 fps. Each tile and reconstructed picture matched the independent libaom model.
VMAF v0.6.1 compares decoded AV1 with its exact I420 input cropped to remove padding.
It measures luma quality and does not establish color fidelity. Each chroma block keeps one average residual.</p>
<section><label>Per-frame VMAF &nbsp; <select id="clip"></select></label>
<canvas aria-label="VMAF trace and 90-point threshold"></canvas><output></output>
<a href="{prefix}-scores.csv">Download every score</a></section>{drift}
<h2>Complete SCU200 routes compared with SU65P capacity</h2>
<div><table><thead><tr><th>Design</th><th>LUTs</th><th>Registers</th><th>BRAM36</th><th>DSPs</th>
<th>Setup / hold (ns)</th></tr></thead>{''.join(rows)}</table></div>
<p>Both designs use zero UltraRAM. Only the SCU200 was built and tested. The live route includes the MIPI PHY, CSI-2, Bayer demosaic, BT.709, I420, LPDDR, AV1 and PCIe. The replay route replaces the camera with host input.</p>
<p><a href="../su65/quality90/README.md">Build and measurement guide</a> ·
<a href="{prefix}-results.json">Summary JSON</a></p></main>
<script>const clips={data};""" + """
const menu=document.querySelector("select"),graph=document.querySelector("canvas"),ctx=graph.getContext("2d");
clips.forEach(([name],i)=>menu.add(new Option(name,i)));
function draw(e){
 const v=clips[+menu.value][1],w=graph.clientWidth,h=graph.clientHeight,s=window.devicePixelRatio||1;
 graph.width=w*s;graph.height=h*s;ctx.scale(s,s);ctx.font="13px system-ui";
 const low=Math.min(85,Math.floor(Math.min(...v)/5)*5),x=i=>36+i*(w-56)/(v.length-1),y=n=>14+(100-n)*(h-44)/(100-low);
 for(let a=low;a<=100;a+=5){ctx.fillStyle="#334858";ctx.fillText(a,3,y(a)+4);
 ctx.strokeStyle=a===90?"#cc5f35":"#d8e2e7";ctx.beginPath();ctx.moveTo(34,y(a));ctx.lineTo(w-20,y(a));ctx.stroke()}
 ctx.beginPath();v.forEach((n,i)=>ctx.lineTo(x(i),y(n)));ctx.lineWidth=1.6;ctx.strokeStyle="#08766e";ctx.stroke();
 ctx.fillText("Frame 1",36,h-8);ctx.fillText(v.length,w-45,h-8);
 const k=e&&e.type==="pointermove"?Math.min(v.length-1,Math.max(0,Math.round((e.offsetX-36)*(v.length-1)/(w-56)))):v.indexOf(Math.min(...v));
 ctx.beginPath();ctx.arc(x(k),y(v[k]),4,0,Math.PI*2);ctx.fillStyle="#14293b";ctx.fill();
 document.querySelector("output").textContent="Frame "+(k+1)+" of "+v.length+" · "+v[k].toFixed(3)+" VMAF · "+v.filter(n=>n<=90).length+" at or below 90";
}
menu.onchange=draw;graph.onpointermove=draw;graph.onpointerleave=draw;window.onresize=draw;draw();
</script></html>"""
    (RESULTS/(prefix+".html")).write_text(page)


if __name__ == "__main__":
    main()
