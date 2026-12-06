# Agilex 5 HEVC luma interpolation

This kernel supplies the horizontal stage of the 8-bit HEVC luma motion-compensation filter. One accepted nine-pixel window computes two neighboring, same-phase eight-tap dot products. The caller supplies edge-extended pixels in increasing column order with the leftmost byte in `pixels[7:0]`. The two signed, unrounded sums retain the coefficient scale of 64 for the caller's vertical pass or final rounding and clipping.

| RTL | Implementation |
| --- | --- |
| `hevc_luma_pair`, `NATIVE=0` (default) | Portable scalar dot products for all four quarter-pel phases. |
| `hevc_luma_pair`, `NATIVE=1` | One Agilex native tensor fixed-point DSP. Two weight columns compute the adjacent sums. A change of phase drains the arithmetic pipeline and loads new weights. |
| `hevc_luma_resident` | Three native DSPs each retain one fractional phase. Phase zero uses a scalar fixed-coefficient path. A tag FIFO preserves input order across all phases. |

Inputs use synchronous `in_valid/in_ready` and outputs use `out_valid/out_ready`. Hold input data and phase stable until accepted. Reset discards in-flight work. Each accepted request reserves space for its result, so a consumer can stall while the DSP pipeline drains. The native backend converts unsigned samples to signed bytes and restores the offset to each result.

## Run the RTL regression

From the repository root, with Verilator 5, GNU Make and a C++ compiler on the path, run the three implementations through the same independent coefficient-table scoreboard.

```sh
rtl/vendor/agilex5/tests/run.sh
```

The script prints `FILTER_PASS` for each implementation and keeps the builds in the reported temporary directory. An optional first argument selects a build directory. An optional second argument replays a whitespace-delimited trace. Each row holds the quarter-pel phase, nine unsigned pixel values and the two expected signed sums. The trace is checked against the independent scoreboard before reaching the RTL. Native simulation uses the handwritten side-feed and arithmetic model in `tests/`.

Each implementation passed 1,133 directed and randomized windows with stalls, reset in flight, and a run accepting at least 96 consecutive windows. In a separate 2,270-window camera-derived trace with an always-ready output, the scalar and phase-resident implementations both took 2,290 cycles including the final drain check. The single-DSP implementation took 24,883 cycles, including 21,786 cycles reloading weights. These measurements cover the filter interface. The reference trace SHA-256 is `051ee51f34cd994da33c805e861b3846e70d7656888145eb40ebabbf9b811ab3`.

## Generate the native DSP

Generate the variation in a separate build directory using Quartus Prime Pro with Agilex 5 device support. The original ES test targeted `A5ED065BB32AE6SR0`. The production modular kit uses a different device. Use the part selected by the target's project and qualify the resulting variation on that device.

```sh
ip_out=$(mktemp -d)
part=A5ED065BB32AE6SR0
ip-deploy --component-name=agilex_native_tensor_dsp --output-name=tensor_gate_tensor \
  --output-directory="$ip_out" --part="$part" \
  --component-parameter=dsp_mode=TENSOR_FXP \
  --component-parameter=dsp_side_feed_ctrl=SIDE_FEED_IN \
  --component-parameter=enable_ena=Yes \
  --component-parameter=enable_clr0=Yes --component-parameter=enable_clr1=Yes
qsys-generate "$ip_out/tensor_gate_tensor.ip" --synthesis=VERILOG \
  --part="$part" --bypass-quartus-project
```

These commands generated the expected QIP and wrapper for the ES part with Quartus Prime Pro 26.3. Add the two SystemVerilog source files to the synthesizing project, with `hevc_luma_pair.sv` first. For either native backend add the generated `tensor_gate_tensor/tensor_gate_tensor.qip` as a `QIP_FILE`. The wrapper presents ten 8-bit input lanes, two side-feed lanes and two 32-bit fixed-point result columns. Keep the behavioral model in the simulation file list only. Check the fitted DSP usage report for tensor fixed-point blocks and close timing on the integrated consumer. Quartus, its device libraries and generated IP are supplied by Altera under their own terms.

## Provenance and board evidence

The two RTL files and the behavioral model and scoreboard come from the Agilex 5 HEVC-to-AV1 demo's `rtl/tensor/` and `sim/tensor/` trees. The lab's JTAG trace on the 065B Modular ES board accepted and retired 2,286 windows in 2,693 cycles with zero mismatches. The trace checked the filter against a stored oracle at 100 MHz. Full camera transcode cadence requires an end-to-end measurement. The recorded image SHA-256 was `ed3c03fde336473d6e99b40c0ca163a192dc0bdc308a595c2fb802f2918ed269`.
