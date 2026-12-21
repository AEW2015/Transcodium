# First Sony inter motion prediction RTL

`avc_uhd_inter_first_predict.sv` accepts an acquired reference-surface handle, a 16×16 luma macroblock origin, and a signed motion vector in quarter-luma units. It issues one clamped planar sample request at a time. The luma modes exercised here are integer copy and diagonal half-sample filtering with the signed six-tap kernel. The half-sample path preserves intermediate precision until the final rounding and clipping. The 4:2:0 chroma path uses bilinear prediction at eighth-chroma phases. [Native source motion and oracle](../sony-first-inter.json)

Both stall tests matched all 768 pre-residual Y, Cb, and Cr predictor samples from stock FFmpeg using the verified original RTL I420 picture as the fetch backing surface. The source B macroblock made 9,728 fetches, including 992 coordinates clamped at the top edge. The source P macroblock made 384 integer fetches. The tests also check a rejected unsupported luma phase, a backing-memory read failure, and recovery. [RTL prediction receipt](sony-inter-motion-rtl.json)

## Reproduce

Use the private source predictor oracle and the private native I-picture replay reconstructed by RTL.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/motion/test_sony_inter_motion_rtl.py \
  "$PRIVATE_MOTION" "$PRIVATE_INTER" "$PRIVATE_I_PICTURE" --verilator "$VERILATOR"
```

The predictor currently consumes a caller-supplied handle and motion vector. The next native reconstruction gate needs the live MVD and coded-pattern/transform/QP state, sequence-aware reference leases, and the original inter residual coefficients. Compare the resulting macroblock against stock reconstructed pixels after residual addition. This worker's single-byte fetch interface is for functional verification.
