# Q80 worker checks

The constant-block table in `worker.sv` covers integer residuals from
−255 to 255 for 8×8 and 16×16 blocks. Use the pinned `generated_dct.sv`
to check the table without changing the worker. The simulation additionally
needs Icarus Verilog 12 with `iverilog` and `vvp` on PATH and a staged
source tree containing `rtl/common/av1_recon_plane.sv`.

Run from `boards/scu200/source/camera/imx477` with `STAGE` and
`SCU200_AV1_FIXED_ASSETS` set to those directories.

```bash
worker=ports/su65/fastworker
python3 -B "$worker/table.py" --asset "$SCU200_AV1_FIXED_ASSETS/generated_dct.sv" --check
python3 -B "$worker/verify.py" "$STAGE" --asset "$SCU200_AV1_FIXED_ASSETS/generated_dct.sv"
```

The optional [software reference](../quality90/model/README.md) uses
`quality.py` to compile a single-tile model. For additional VMAF estimates,
pass your own padded 1920×1088 I420 file to `quality.py --source` or
`refresh.py --source`. The refresh experiment needs at least two frames
and estimates cycle costs from coefficient activity.
