# Single-tile Q80 software reference

The model specializes the checkout’s
[fixed-picture C reference](../../../../../../tests/prores_reference_oracle.c)
in a temporary directory. It keeps the first 28 luma scan positions and
uses the signed nearest mean for chroma DC. The output is a software
reference for checking tiles and decoded pixels. It does not measure RTL
timing or camera throughput.

Use Python 3.11 or newer, a C11 compiler (`CC`, default `cc`) and libaom
3.8.2. Set `SCU200_LIBAOM_SOURCE` to its source tree and
`SCU200_LIBAOM_BUILD` to the matching directory containing `libaom.a` and
generated `config/` headers. Use absolute paths, especially for stream
tests that change directories. Instrumented builds may also need
`SCU200_LIBAOM_PROBE_INCLUDE`. See the [source prerequisites](../../../../../../README.md)
and [FFmpeg requirements](../../../fixtures/README.md).

Run from `boards/scu200/source/camera/imx477`. This example makes three
synthetic 1920×1088 I420 pictures. Each frame contains 1920×1080 visible
pixels, eight neutral luma rows and four neutral rows on each chroma plane.
Each complete frame occupies 3,133,440 bytes.

```bash
model=ports/su65/quality90/model
work=$(mktemp -d)
python3 -B - "$work/demo.i420" <<'PY'
from pathlib import Path
import sys
with Path(sys.argv[1]).open("wb") as out:
    for y in (80, 92, 136):
        out.write(bytes([y]) * (1920 * 1080))
        out.write(b"\x80" * (1920 * 8 + 2 * 960 * 544))
PY
python3 -B "$model/oracle.py" --period 1 --out "$work/intra"
python3 -B "$model/verify.py" --period 1 --oracle "$work/intra" "demo=$work/demo.i420"
```

Expect `matched_dav1d` and `q80_headers` to equal 3. Use the same period
for both commands. Period 1 makes every picture intra, 30 selects a keyframe
every 30 pictures and 0 selects only the first. Without `--out`, the model
builds `.oracle` or `.oracleN` in this directory for the measurement tools.

For optional quality estimates, install the `vmaf` CLI with model
`vmaf_v0.6.1` and use a fresh output directory for each input set.

```bash
python3 -B "$model/sweep.py" --clips "demo=$work/demo.i420" --policies 28,1 --mean-uv --save "$work/runs"
python3 -B "$model/summarize.py" --runs "$work/runs" --out "$work"
```

Only use `--samples` if you intend to save source-derived coefficient traces.
