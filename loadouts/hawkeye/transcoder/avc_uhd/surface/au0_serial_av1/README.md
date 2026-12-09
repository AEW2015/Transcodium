# Native Sony AU0 to q116 AV1 in one model

The opt-in Verilator deck passes the original compressed Sony AU0 through the live H.264 decoder, UHD I420 write fence, Bank A reread, 2×2 scaler and addressed NV12 placement. The complete NV12 fence starts the unchanged two-tile AV1 stripe packet encoder from paired base `a43436fe…`. Its single-beat DDR reads use that run's committed NV12 placement bytes, with tight Y and UV plane addresses. All 17 source stripes are available at the full-raster fence. [Live scaler control](../au0_serial_scale/README.md) · [Exact AV1 paired source receipt](../../../av1/mode/stripe_quality/p1-q116-level41-high-paired-model-result.json)

The test checks each NV12 address, every stripe retirement, the packet tail and the returned frame lease. The encoded access unit must declare Main Level 4.1 High tier and qindex 116. Both stock libdav1d and libaom decoders must produce one complete, identical 1920×1080 I420 frame. The one-picture quality score compares their output with the same-run RTL NV12 surface.

The replay matched the original serial decoder and scaler cycles. AV1 retired **97,200** 32-byte reads and all **17 stripes**, with ten peak pending reads. It produced a single **69,776-byte** OBU packet. Both decoders returned the same complete I420 picture. Compared with the same-run NV12 surface, that picture measured **90.891 VMAF**, **41.40 dB luma PSNR**, and **0.962631 SSIM**. [Sealed live AV1 receipt](sony-au0-serial-av1-live.json)

| Measured event | Model cycle |
| --- | ---: |
| Final Sony decoder terminal | 97,838,114 |
| UHD write fence and scaler start | 97,852,615 |
| NV12 fence and AV1 start | 99,991,512 |
| Final AV1 stripe DDR response | 102,735,506 |
| Final AV1 byte accepted | 103,169,991 |
| AV1 completion | 103,169,994 |

The AV1 stage took **3,178,482 cycles** after the NV12 fence, or **25.428 ms** at an assumed 125 MHz. The entire serial schedule took 825.360 ms at the same assumed clock.

The model uses one clock and two addressed DDR ranges. Its result covers one original compressed-to-compressed access unit in RTL simulation. Arria 10 routing, physical DDR, the actual clock-domain crossings and sustained Sony playback are separate acceptance gates.

Use the same sealed archive roots as the [serial AU0 decoder replay](../au0_serial_picture/README.md) and the `model-project` of the exact `a43436fe…` paired AV1 source deck. Give the replay a fresh output directory.

```sh
ionice -c3 nice -n 17 python3 replay_au0_serial_av1.py \
  "$PRIVATE_FFMPEG_REFERENCE" "$NATIVE_AU0_WORK" "$CONTEXT_WORK" "$BYPASS_WORK" \
  "$AV1_MODEL_PROJECT" "$AU0_SERIAL_AV1" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```
