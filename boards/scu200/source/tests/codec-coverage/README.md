# SCU200 codec route coverage simulation

Two additional routes cover all three missing codec stages once an HEVC RTL encoder is available. **AVC → HEVC** exercises AVC decode and HEVC encode. **HEVC → AVC** exercises AVC encode using the existing HEVC decoder and scaler. The tests below add an AVC I_PCM diagnostic encoder and decoder, then reuse the existing restricted AV1 core to check AVC ingress in RTL. ProRes → AVC reuses the same AVC encoder to check the 10-bit 4:2:2 input path.

## Results

Verilator ran the codec stages with deterministic stalls. The HEVC and ProRes decoder-to-scaler replay used a 256-bit AXI memory model. The testbench passed exact visible surfaces between stages and converted between NV12 raster order and AVC macroblock order. These results establish staged codec and surface compatibility. Integrated hardware still needs the raster-to-macroblock reader and writer, joined buffering and fences, routed timing, and native DMA.

| Route | Input and output | Result |
| --- | --- | --- |
| **HEVC → AVC** | Two synthetic UHD Main IDR/skip-P pictures → 1080p AVC | **Staged RTL pass.** Stock HEVC decode matched 24,883,200 UHD NV12 bytes. The independent box scaler matched 6,220,800 bytes. The AVC RTL emitted 6,299,580 exact bytes and stock H.264 decode reproduced both 1080p rasters. Only the IDR wrote a frame surface. |
| **ProRes → AVC** | Two distinct generated UHD ProRes 422 Standard pictures → 1080p AVC | **Staged RTL pass.** The two-lane ProRes decoder, 4:2:2 conversion and scaler matched every UHD and HD NV12 byte. The same AVC encoder emitted 6,299,580 bytes and stock decode matched every visible sample. |
| **AVC → AV1** | Three distinct generated 1080p AVC I_PCM pictures → 1080p AV1 | **Staged RTL pass.** The AVC decoder matched all samples, exercised emulation-prevention removal, rejected an early end marker, and recovered on reset. The AV1 RTL emitted 6,358 bytes across three keyframes. Libdav1d and libaom matched the independent encoder reconstruction. |
| **AVC → AVC** | Same three generated 1080p pictures → 1080p AVC | **Staged RTL pass.** Decoded macroblocks passed through the same AVC encoder. The output matched the independent Annex B fixture byte for byte, including emulation-prevention bytes. |
| **AVC → HEVC** | Same three generated 1080p pictures → 1080p HEVC | **Hybrid pass.** The AVC decode ran in RTL. Software libx265 emitted 25,247 bytes in lossless mode, and stock HEVC decode matched the reconstructed NV12. An HEVC output RTL kernel remains open. |
| **HEVC → AVC, natural footage** | Historical UHD Boat IDR/skip-P fixture → 1080p | **Failed at the decoded UHD raster check.** With the consolidated HEVC source, the first difference was at zero-based luma byte 65 of the first picture, where the RTL gave 174 and stock decode gave 173. Original AUD boundaries and the archived stock oracle reproduced the difference. The AVC encoder received no natural-footage result from this test. |

The two synthetic UHD front ends returned the second scaled surface after 4,567,412 clocks for HEVC and 4,567,338 clocks for ProRes, measured from the first scaled completion. The 1080p AVC encoder emitted two pictures in 7,271,614 clocks including testbench stalls. These are individual stage measurements. File handoffs and separate simulations leave the combined cadence unknown.

The AVC core accepts one fixed progressive 8-bit 4:2:0 geometry with all-IDR I_PCM syntax, known SPS/PPS and padding cropped from 1088 to 1080 lines. It exercises access-unit framing, sample order, valid/ready, and stock compatibility. The roughly 3.15 MB per picture exceeds the current 192 KiB result slot by about 16× and would require about 94.5 MB/s at 30 fps before transfer overhead. A delivery encoder needs predictive and residual coding, and a native output test needs a sized transport and descriptor contract. [H.264 recommendation](https://www.itu.int/rec/T-REC-H.264/en) · [SCU200 board evidence](../../../README.md)

## Reproduce

From `boards/scu200/source`, use the project simulation container or an environment with Verilator, a C++ compiler, Python, and FFmpeg with ProRes, x265, libdav1d and libaom. The first two commands generate their own fixtures. Each run creates an ignored directory under `work/`, or uses a separate empty directory set through `SCU200_COVERAGE_OUT`.

```sh
tests/codec-coverage/run.sh
tests/codec-coverage/run.sh hevc-synthetic
tests/codec-coverage/run.sh hevc-to-avc /path/to/boat-idr-skip-p.hevc
```

The final command repeats the natural-footage investigation given the original fixture. The tested two-picture Annex B input has SHA-256 `80177839261df7a16947dc74be9790ac5e13c937c3ec5aa3d0b968a7dd11d537`. In the lab workspace, the fixture is `work/transcode-demo/overnight-2026-12-04/hevc-main-closed-gop-audit/uhd-ip/fixture/input.hevc`. [Lab source map](../../../../../benchmarks/scu200/README.md#lab-source-map) For exact synthetic case provenance and output comparison, retain each run's `outputs.sha256` and the compact pass summaries. The input rasters and encoded streams regenerate in the output directory.

The standalone SCU200 image runs the AVC encoder and decoder together and returns a byte count and CRC32 over UARTB. [Build and board test](board/README.md)
