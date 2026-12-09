# Native Sony AU0 to HEVC PCM in one model

The opt-in Verilator deck joins the previously sealed live Sony Annex B decoder, UHD I420 write fence, DDR reread, 2×2 scale and addressed NV12 placement to P4's unchanged four-sample NV12 reader and HEVC PCM encoder. The HEVC start handshake consumes the complete scaler report and opens a second modeled DDR range at `0x1fe000000`. That range contains only the bytes written by the live RTL NV12 placement in the same run. [Exact live scale control](../au0_serial_scale/README.md)

The P4 reader sees tightly pitched 1920-byte Y and UV rows, needs no separately stored padded rows, and generates the coded 1088 bottom padding by rereading the final visible rows. The model verifies each requested address, every 32-bit coded sample, and all ordered read retirements. The raw HEVC packet comes from the PCM encoder and must match the previous standalone AU0 stream digest. Independent FFmpeg and libde265 decodes must match the entire visible 1920×1080 scaled I420 raster. [Standalone PCM and decoder receipt](../../../../tests/sony-native-scaler/sony-au1-au2-au0-1080p-av1-hevc.json)

The deck uses one test clock and two addressed ranges in modeled memory. It establishes one live compressed-to-compressed access unit in RTL simulation. Arria 10 routing, physical DDR, the P4 CDC shell and continuous Sony clip acceptance require separate measurements.

The run preserved the original decoder and scaler observations cycle for cycle. The reader retired **97,920** 32-byte NV12 reads with eight peak outstanding and delivered all **783,360** padded sample words. The RTL produced a **3,149,860-byte** HEVC Main I_PCM access unit, byte-identical to the sealed standalone P4 encoder result. FFmpeg and libde265 each matched the **3,110,400 visible I420 bytes** of the same-run scaler. [Joined result and source pins](sony-au0-serial-hevc-live.json)

| Measured event | Model cycle |
| --- | ---: |
| Final Sony decoder terminal | 97,838,114 |
| UHD write fence and scaler start | 97,852,615 |
| NV12 fence and HEVC start | 99,991,512 |
| Final HEVC reader response | 101,108,621 |
| Final encoded word accepted | 101,108,828 |
| HEVC completion | 101,108,829 |

The P4 NV12 reread and HEVC encode took **1,117,317 cycles** after the NV12 fence. At an assumed 125 MHz, that is **8.939 ms**, with **808.871 ms** for this entire serial picture schedule.

Use the same sealed native archive roots as the [serial AU0 decoder replay](../au0_serial_picture/README.md), plus the `model-project` of the paired P4 `4dd19d0…` source deck. Give each replay a fresh output directory.

```sh
ionice -c3 nice -n 17 python3 replay_au0_serial_hevc.py \
  "$PRIVATE_FFMPEG_REFERENCE" "$NATIVE_AU0_WORK" "$CONTEXT_WORK" "$BYPASS_WORK" \
  "$P4_MODEL_PROJECT" "$AU0_SERIAL_HEVC" --verilator "$VERILATOR" \
  --ffmpeg "$FFMPEG" --dec265 "$DEC265"
```
