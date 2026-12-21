# HawkEye 1080p AV1 stripe quality replay

`run_stripe_quality.py` simulates the AV1 stripe source, predictor, transform, quantizer, entropy writer, packet assembler and Bank A read interface. The testbench checks read service and retirement fences, then captures each complete packet. FFmpeg decodes the stream independently with dav1d and libaom and requires identical I420 output from both. VMAF v0.6.1 scores those pictures against the exact NV12 surfaces fed to the encoder. The runner retains each frame's score, the mean, the linearly interpolated fifth percentile and the minimum. `--compare-software` also records an all-intra 2×1 libaom result, including the delivered bitrate difference.

Use `--source-is-nv12` with an independently verified 1920×1080 FPGA scaler capture. Without that option, the runner independently decodes a 3840×2160 8-bit 4:2:0 source and feeds the decoded samples into the 2× box scaler RTL model. The scaler output is checked sample by sample in the C++ harness. This runner measures the encoder in simulation. The [integrated P1 replay](../p1_stripe/README.md) covers the original Blackmagic packets through the modeled PCIe, DDR, ProRes decoder, scaler and live AV1 path.

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/stripe_quality/run_stripe_quality.py \
  "$SCALER_NV12" "$QUALITY_RUN_DIRECTORY" --source-is-nv12 --frames 300 \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --compare-software
```

## Held-out first-frame capacity check

The recovered 300-picture 1080p NV12 surface file has SHA-256 `f76c661beb92a9da8c9d3b25fa6c73c8cbe7cc7dac3dad95e1e452faf4a5b372`. Frame zero is `3bd4c8f6e6964a0e7888e4dcc542d81dacff1175c2ab3f9a1da4e5a8e8fb9c74`. This receipt identifies the scaler surface by hash because the compressed input from the earlier run could not be independently recovered.

The default qindex 120 stripe profile fills the 32,768-byte left tile scratch on the first frame. With 49,152 bytes of scratch, the left range writer still fills it. By that cycle the right tile has produced 21,806 bytes. With 65,534 bytes of scratch, both tiles finish at 49,607 and 21,806 bytes. The complete packet requires **71,442 bytes**, including 29 bytes of syntax. The assembler rejects it for exceeding the 65,536-byte transport slot by **5,906 bytes**. No packet retires in any of the three runs. [First-frame capacity receipt](held-out-first-frame.json)

Use `--frames 1` to reproduce the fault, or add `--probe-tile-capacity 49152` or `--probe-tile-capacity 65534` to repeat the diagnostic. The tile-only probes enforce the 65,536-byte complete packet limit and reserve 15 bytes of that limit for the temporal delimiter and sequence OBU. The runner records `fault.json` and exits nonzero before it retires a failed frame. `--probe-qindex` changes the diagnostic model's transform quantizer, coefficient CDF initialization and frame header together. Qindex 120 is the checked-in production profile.

Both diagnostic settings below used 48 KiB tile scratch and produced byte-identical I420 output from the two independent decoders. The cycle projections cover the standalone stripe model with DDR response latency and egress stalls.

| Qindex | Complete packet bytes | Slot margin in bytes | First-frame VMAF | Modeled fps at 125 MHz |
| --- | ---: | ---: | ---: | ---: |
| 132 | 63,027 | 2,509 | 87.043 | 31.13 |
| 152 | 51,219 | 14,317 | 84.979 | 33.28 |

The q132 probe also retired the first 16 held-out pictures at 15.148 Mb/s. The largest complete packet was 63,326 bytes, and both decoders matched every output sample. VMAF was 86.84 mean, 85.82 p05 and 85.79 minimum over 0.534 seconds of distinct content. The worst stripe release took 4,024,730 modeled cycles, or 31.06 fps at 125 MHz. [16-picture q132 receipt](held-out-q132-continuity.json)

## 128 KiB q120 packet experiment

With a 131,072-byte complete packet limit and 65,534-byte tile scratch, the q120 stripe model retires the same held-out first frame at **71,442 bytes**. Dav1d and libaom produce identical I420, and this frame scores **88.149** VMAF at a 17.129 Mb/s equivalent playback rate. The stripe took 4,180,436 modeled cycles, or **29.90 fps** at 125 MHz, before any ProRes decode or host transfer time.

The q120 wide experiment also retired all **300 distinct pictures** from the recovered scaler capture. The 10.010-second clip decoded identically with dav1d and libaom, averaged **17.121 Mb/s**, and peaked at **72,401 bytes** per packet. VMAF was **87.320 mean / 86.451 nearest-rank p05**, pooled PSNR was **34.05/47.31/42.68 dB** for Y/Cb/Cr and mean SSIM was **0.965289**. The average sequential stripe service was **30.257 modeled fps** at 125 MHz and the worst picture took **4,188,527 cycles / 29.843 modeled fps**. The clip misses the 90 mean VMAF floor and its slowest picture exceeds the 32 Hz release interval. [Three-hundred-picture q120 receipt](held-out-q120-300-result.json)

At q104 the same first picture fits the wide slot at **80,763 bytes** and the independent decoders still agree. The equivalent playback rate is **19.364 Mb/s**, VMAF is **89.098** and standalone stripe service is **4,387,792 cycles**, or **28.49 modeled fps**. The exploratory probe costs 9,321 bytes and 207,356 cycles to gain 0.949 VMAF on this picture. [Wide-packet and q104 probe receipts](wide-q120-packet-result.json)

The q104 control's left tile took 4,293,583 cycles to buffer. It spent 1,676,966 cycles with a symbol waiting at the range writer, 1,658,864 with a coefficient interval waiting for that writer and 78,742 waiting for an unaccepted resident pixel request. The right tile buffered first despite 869,817 resident request-wait cycles. The counters overlap across stages. [Tile occupancy and candidate receipt](q104-tile-throughput.json)

Registering the equiprobable binary interval at token admission lets those tokens skip the separate SCALE state. The candidate removes all 114,810 such cycles on the left tile and cuts stripe release by **117,440 cycles (2.68%)** to **4,270,352 cycles** or **29.27 fps** at 125 MHz. It reproduces every byte of the q104 packet and every decoded sample. The same staged writer also matches the existing instrumented libaom trace across 12 tiles and 3,013,255 symbols, reducing the summed range writer cycles from 14,804,308 to 14,227,026. This experiment measures cycle count in simulation. [Tile occupancy and candidate receipt](q104-tile-throughput.json)

A second candidate skips the SHIFT state when a regular interval is already normalized. It commits the same low and range values and leaves the bit count intact before byte spills or carry repair. It removes 161,380 SHIFT cycles on the left and 101,078 on the right. With both changes, q104 retires in **4,126,504 stripe cycles**, or **30.29 modeled fps**. It reproduces the identical 80,763-byte AV1 packet, both decoder digests and the pinned 12-tile libaom trace. The 32 Hz workload still needs another 220,254 cycles per picture of margin at 125 MHz. [Combined range writer comparison](q104-tile-throughput.json)

At q88 with both range-writer changes, the first picture uses 62,246 bytes of left scratch and 28,018 of right scratch within the 65,534-byte per-tile bound. The complete 90,293-byte packet decodes identically with dav1d and libaom. It scores **89.267 VMAF** at a **21.649 Mb/s** equivalent bitrate and **4,315,712 stripe cycles**, or **28.96 modeled fps**. Compared with the combined q104 build, q88 uses 9,530 more bytes and 189,208 more cycles for a 0.169 VMAF gain on this picture. [q88 first-frame receipt](wide-q120-packet-result.json)

The current frame header sets all deblocking strengths to zero, and the sequence header disables CDEF and restoration. A separate header experiment retained the same q88 and all 90,266 bytes of the tile length and coded tile data. Both decoders agreed at every tested luma strength. Strengths 0, 8, 16, 24 and 32 scored VMAF **89.267, 89.141, 89.153, 89.157 and 89.159** on the same picture. The nonzero levels add two bytes to the header. [Deblocking sensitivity receipt](q88-deblocking-result.json)

The quantizer zeroes frequencies outside the configured square before entropy coding and inverse reconstruction. Extending only the q104 luma window from 20×20 to 22×22, with the combined range writer and chroma held at 10×10, raises first-picture VMAF from **89.098 to 90.913**. Six distinct pictures measured **91.064 mean VMAF**, **90.913 nearest-rank p05**, **35.43/47.83/42.81 dB PSNR** for Y/Cb/Cr and **0.972952 mean SSIM** at **21.389 Mb/s**. The worst stripe release was **4,318,455 cycles**, or **28.946 fps** at 125 MHz, and the largest packet was 89,321 bytes. This continuity replay covers 0.2002 seconds. [Luma retention receipt](q104-luma-retention-result.json)

The 22×22 left tile buffered 61,316–61,481 cycles later than the right tile on all six pictures. The fixed 15:15 superblock split gives each tile 30 leaf columns and 2,880 native lines of stripe storage. A 12:18 split would require 24 and 36 leaf columns and 2,304 and 3,456 native lines. The right tile would exceed the current 5-bit leaf coordinate and 4-bit superblock column counter, and the resident column demux, right input origin, border RAMs, bottom-row coefficient context, end markers and AV1 nonuniform tile header would need to be changed together. [Per-picture tile timing](q104-luma-retention-result.json)

Keeping the current tile geometry and using 21×21 luma on the left and 22×22 on the right saves 83,278 cycles on the first picture. The right tile reproduces all its previous bytes. The full packet uses 85,903 bytes and both decoders agree. This q104 variant scores **90.001 VMAF** at **4,227,356 cycles / 29.57 modeled fps**. [Asymmetric luma retention receipt](q104-luma-retention-result.json)

At q120 with symmetric 22×22 luma, 10×10 chroma and the combined writer, the first picture uses 54,678/23,497 tile bytes and a 78,204-byte packet. Both stock decoders match. It scores **89.976704 VMAF** at **18.750 Mb/s** and **4,111,657 stripe cycles / 30.401 modeled fps**. This point cleared the 30 fps probe but missed the exact 90 VMAF threshold by 0.023296. [q120 luma retention receipt](q104-luma-retention-result.json)

Qindex 118 with the same frequency windows and range writer scores **90.394 mean VMAF**, **90.368 nearest-rank p05**, **35.20/47.32/42.51 dB PSNR** for Y/Cb/Cr and **0.968830 mean SSIM** across six distinct pictures at **19.116 Mb/s**. Both decoders produced the same samples, the largest packet was 79,843 bytes and the worst stripe release was **4,143,639 cycles / 30.167 modeled fps**. The six pictures span 0.2002 seconds. The worst frame exceeds the 32 Hz cycle budget at 125 MHz. [q118 luma retention receipt](q104-luma-retention-result.json)

The ten-second q118 baseline retired all **300 distinct pictures** from the detailed mixer capture. Both stock decoders agreed. The clip measured **89.494 mean VMAF / 88.565 nearest-rank p05**, **35.25/47.40/42.72 dB** pooled PSNR for Y/Cb/Cr and **0.967957** mean SSIM at **18.968 Mb/s**. The largest packet was **80,199 bytes**. Average stripe service was **30.656 modeled fps** at 125 MHz, and the worst picture took **4,143,639 cycles / 30.167 modeled fps**. The clip misses the 90 mean VMAF floor. [Three-hundred-picture q118 baseline receipt](held-out-q118-300-result.json) · [Mixer source provenance](held-out-300-source.json)

Folding regular normalization into interval calculation removes a state visit for each regular token and preserves the range and carry arithmetic. On the same first detailed q118 picture, stripe release improved from **4,133,095 to 3,812,893 cycles**, or **32.784 modeled fps** at 125 MHz. The AV1 packet was still exactly **79,414 bytes**, both decoder hashes matched, and VMAF remained **90.410874**. The candidate also matched all 12 coded tile payloads in the frozen **3,013,255-symbol** libaom trace. The first picture has **93,357 cycles** of modeled margin at 32 Hz. Routed timing and sustained acceptance remain open. [Regular normalization result](q118-regular-interval-result.json)

An isolated candidate commits fixed one- and two-bit shifts in the interval stage. The same frozen libaom trace matched all **3,013,267 arithmetic checkpoints** and all **314,750 bytes** across 12 tiles. The writer alone took **9,541,612 cycles**, down from **10,471,287** with separate short shifts. Full-frame throughput and routed timing remain open. [Fixed-shift token comparison](regular-fixed-shift-result.json)

Across the same six distinct detailed pictures, every AV1 byte matched the previous q118 capture and both decoders agreed. Worst stripe service was **3,821,419 cycles / 32.710 modeled fps**, with **84,831 cycles** of margin at 32 Hz. The six pictures kept **90.394 mean VMAF / 90.368 nearest-rank p05**, **35.20/47.32/42.51 dB** PSNR for Y/Cb/Cr and **0.968830** mean SSIM. This is a 0.2002-second simulation. [Six-picture normalization result](q118-regular-interval-result.json)

The quantizer comparison uses the same 18 mixer pictures in three contiguous windows at source indices 0–5, 148–153 and 239–244. These windows include the q118 control's largest packet and longest modeled stripe release. The original q118 packets score **89.598 mean VMAF** on those same windows. The candidates use the faster regular interval writer.

| Qindex | Luma window | Mean VMAF | Peak packet | Worst stripe cycles |
| ---: | :--- | ---: | ---: | ---: |
| 117 | 22×22 | 89.790 | 80,566 bytes | 3,826,404 |
| 116 | 22×22 | 89.832 | 81,431 bytes | 3,838,946 |
| 112 | 22×22 | 89.975 | 84,119 bytes | 3,877,283 |
| 118 | 23×23 | 90.034 | 83,132 bytes | 3,875,624 |
| 117 | 23×23 | 90.166 | 83,510 bytes | 3,880,285 |

All candidates stayed within 3,906,250 modeled stripe cycles on these windows. At 23×23, q117 gains **0.568 mean VMAF** over the same-window control and keeps **25,965 cycles** of modeled margin. That profile was selected for the full 300-picture replay. [Mixer quality-window receipt](qindex-mixer-window-result.json)

The selected q117 profile retired **300 distinct pictures in 10.010 seconds** at **19.748 Mb/s** with identical stock decoder output. Its **89.979906 mean VMAF** falls **0.020094** below the required mean. It scored **89.015703 p05**, **35.735/47.442/42.748 dB** pooled PSNR for Y/Cb/Cr and **0.968626** mean SSIM. Worst stripe service was **3,880,285 cycles / 32.214 modeled fps** at 125 MHz, within 32 Hz, with an **83,524-byte** maximum packet and **58,377/26,408 bytes** of peak left/right tile scratch. [Full q117 replay receipt](held-out-q117-luma23-300-result.json)

The archived first libaom attempt from the q120 reference run delivers **19.198 Mb/s** on the same 300 mixer surfaces, **2.786%** below the q117 capture. Both stock decoders agreed on all 300 all-intra pictures. The software stream scored **96.849 mean VMAF / 96.753 p05**, **53.378/55.015/55.314 dB** pooled PSNR for Y/Cb/Cr and **0.998402** mean SSIM. [Rate-matched q117 software comparison](held-out-q117-luma23-software-result.json)

```sh
python3 "$stripe/score_software_av1_reference.py" "$SCALER_NV12" \
  "$stripe/held-out-q117-luma23-300-result.json" "$Q117_SOFTWARE" \
  --ffmpeg "$FFMPEG" --archive-first-attempt "$Q120_SOFTWARE/result.json" \
  --archived-obu-sha256 d96ec9c1b1f745275e2d91ccf280ec1ba8dd22a3cd4f002024f39e44d53d3a5c
```

The q116 profile keeps the 23×23 luma window and the faster regular interval writer. On the same 21 mixer pictures, it gains **0.123884 mean VMAF** over q117, including gains of **0.129** and **0.189** on the two six-picture windows with the lowest q117 means. The trial also includes the q117 peak packet and worst modeled cycle count. The q116 peak packet was **84,440 bytes**, peak tile scratch was **58,997/26,441 bytes**, and worst stripe service was **3,894,339 cycles / 32.098 modeled fps**. [q116 paired-window receipt](q116-hard-window-result.json)

Over the **300 distinct mixer pictures in 10.010 seconds**, q116 reached **90.139268 mean and 89.151947 nearest-rank p05 VMAF**, clearing both quality floors on this clip. Both stock decoders produced identical output. Delivery was **19.972 Mb/s**, pooled PSNR was **35.745/47.482/42.774 dB** for Y/Cb/Cr and mean SSIM was **0.968833**. The slowest frame took **3,894,339 modeled cycles / 32.098 fps** at 125 MHz, leaving **11,911 cycles** inside the 32 Hz interval. The complete packet peaked at **84,460 bytes**, with peak left/right tile scratch of **58,997/26,687 bytes**. [q116 mixer quality and cycle receipt](held-out-q116-luma23-300-result.json)

The one-thread, all-intra libaom reference delivered **19.983 Mb/s**, within **0.057%** of the q116 capture. It scored **96.911255 mean and 96.799506 p05 VMAF**, pooled Y/Cb/Cr PSNR of **53.775/55.338/55.635 dB** and mean SSIM of **0.998492** with matching stock decodes. [q116 rate-matched software comparison](held-out-q116-luma23-software-result.json)

```sh
python3 "$stripe/probe_stripe_quality_windows.py" prepare "$SCALER_NV12" "$Q117_CAPTURE" \
  "$stripe/held-out-q117-luma23-300-result.json" "$Q117_HARD_WINDOWS" --hardest --ffmpeg "$FFMPEG"
python3 "$stripe/profile_stripe_tiles.py" "$SCALER_NV12" "$Q116_PROFILE" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --probe-qindex 116 --luma-frequencies 23 \
  --merge-regular-normalize
python3 "$stripe/probe_stripe_quality_windows.py" replay \
  "$Q116_PROFILE/av1_camera_bank_a_packet_tb-obj/Vav1_camera_bank_a_packet_tb" \
  "$Q116_PROFILE/result.json" "$Q117_HARD_WINDOWS" "$Q116_HARD_WINDOWS" --ffmpeg "$FFMPEG"
```

The two-worker q116 replay uses the archived executable and probe receipt because the Verilator binary embeds its source paths. At the picture 150 boundary, the cold-start replay and continuous control produced identical packet bytes, cycle counters and tile traces for pictures 150 and 151. The split preserves both the two-slot address phase and the five-frame DDR jitter phase. [Phase-boundary receipt](q116-shard-boundary-result.json)

```sh
python3 "$stripe/replay_q116_shards.py" "$SCALER_NV12" \
  "$Q116_ARCHIVED_PROFILE/av1_camera_bank_a_packet_tb-obj/Vav1_camera_bank_a_packet_tb" \
  "$Q116_ARCHIVED_PROFILE/result.json" "$Q116_FULL_REPLAY" --ffmpeg "$FFMPEG"
```

To repeat the 300-picture capture with a fresh source build, use the ordered single-worker harness and the same scorer.

```sh
mkdir "$Q116_ORDERED_CAPTURE"
"$Q116_PROFILE/av1_camera_bank_a_packet_tb-obj/Vav1_camera_bank_a_packet_tb" \
  "$SCALER_NV12" "$Q116_ORDERED_CAPTURE/camera.av1.obu" 300 38 4 > "$Q116_ORDERED_CAPTURE/packets.log"
python3 "$stripe/score_captured_stripe.py" "$SCALER_NV12" "$Q116_ORDERED_CAPTURE" \
  "$Q116_PROFILE/result.json" "$Q116_ORDERED_SCORE" --frames 300 --ffmpeg "$FFMPEG"
```

```sh
mkdir "$Q116_LIBAOM_TRIAL"
"$FFMPEG" -nostdin -hide_banner -v error -xerror -f rawvideo -video_size 1920x1080 \
  -pixel_format nv12 -framerate 30000/1001 -i "$SCALER_NV12" -frames:v 300 \
  -c:v libaom-av1 -usage realtime -cpu-used 8 -tiles 2x1 -g 1 -lag-in-frames 0 \
  -threads 1 -row-mt 1 -pix_fmt yuv420p -b:v 17810000 -f obu "$Q116_LIBAOM_TRIAL/trial.obu"
cp "$stripe/q116-mixer-libaom-trial.json" "$Q116_LIBAOM_TRIAL/result.json"
python3 "$stripe/score_software_av1_reference.py" "$SCALER_NV12" \
  "$stripe/held-out-q116-luma23-300-result.json" "$Q116_SOFTWARE_SCORE" \
  --ffmpeg "$FFMPEG" --preencoded-trial "$Q116_LIBAOM_TRIAL/result.json"
```

```sh
stripe=loadouts/hawkeye/transcoder/av1/mode/stripe_quality
python3 "$stripe/profile_stripe_tiles.py" "$SCALER_NV12" "$TILE_CONTROL" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 "$stripe/profile_stripe_tiles.py" "$SCALER_NV12" "$TILE_CANDIDATE" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --fast-binary
python3 "$stripe/profile_stripe_tiles.py" "$SCALER_NV12" "$TILE_ZERO_SHIFT" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --fast-binary --skip-zero-shift
python3 "$stripe/profile_stripe_tiles.py" "$SCALER_NV12" "$Q118_REGULAR" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --probe-qindex 118 --luma-frequencies 22 \
  --merge-regular-normalize
python3 "$stripe/probe_regular_fixed_shifts.py" "$Q118_REGULAR/av1_tile_range_writer.sv" \
  "$LIBAOM_TOKEN_TRACE" "$FIXED_SHIFT_PROBE" --verilator "$VERILATOR"
python3 "$stripe/probe_stripe_quality_windows.py" prepare "$SCALER_NV12" "$Q118_CAPTURE" \
  "$Q118_SCORE" "$QUALITY_WINDOWS" --ffmpeg "$FFMPEG"
python3 "$stripe/profile_stripe_tiles.py" "$SCALER_NV12" "$QINDEX_PROFILE" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --probe-qindex "$QINDEX" --luma-frequencies "$LUMA_WINDOW" \
  --merge-regular-normalize
python3 "$stripe/probe_stripe_quality_windows.py" replay \
  "$QINDEX_PROFILE/av1_camera_bank_a_packet_tb-obj/Vav1_camera_bank_a_packet_tb" \
  "$QINDEX_PROFILE/result.json" "$QUALITY_WINDOWS" "$QINDEX_WINDOWS" --ffmpeg "$FFMPEG"
```

The first DDR stripe took 15,880 cycles to become available. The remaining 16 stripes were ready when requested. The continuous 71,427-byte Frame OBU drain took 83,331 cycles including stalls, or 1.99% of stripe service time. Between initial stripe availability and that drain the two tile paths consumed 4,081,223 cycles, including reads from resident stripes and synchronization at stripe boundaries. This interval alone exceeds the 3,906,250-cycle budget for the 32 Hz workload by 174,973 cycles. Changing from q120 to q132 on the same frame saved 164,578 cycles, with 154,761 of those cycles saved before Frame OBU drain. The timing receipt derives the drain from accepted bytes and the fixed output-ready pattern. The external read latency sum includes overlapping requests. [Wide-packet receipts](wide-q120-packet-result.json)

Each tile consumed 261,120 resident words. The feeder requires at least 652,800 cycles per tile for the request, response and upper luma sample handshakes. Those cycles can overlap transform and entropy work. The q-dependent difference occurred with the same resident read count. Per-tile final-ready timestamps, coefficient backpressure and range-writer state counts would locate the difference inside tile production.

The isolated native transport model then sends that exact packet through the P1 AXI egress writer and C2H core with bounded stalls. It verifies all payload bytes, all 2,233 DDR write responses before the egress fence, 2,233 DDR reads at slot 1, tail byte enables, the marker at host byte 71,456 and acknowledgement of DMA ownership. A separate 131,072-byte synthetic payload exercises the exact capacity and the widened 18-bit writer completion count. [Wide-packet receipts](wide-q120-packet-result.json)

```sh
stripe=loadouts/hawkeye/transcoder/av1/mode/stripe_quality
python3 "$stripe/run_stripe_quality.py" "$SCALER_NV12" "$WIDE_CAPTURE" \
  --source-is-nv12 --frames 1 --probe-tile-capacity 65534 --probe-packet-capacity 131072 \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 "$stripe/replay_wide_av1_transport.py" "$P1_STRIPE/model-project" \
  "$WIDE_CAPTURE/camera.av1.obu" "$WIDE_TRANSPORT_LOGS" --verilator "$VERILATOR"
```

Increasing both tile scratch buffers from 32,768 to 65,534 bytes adds 65,532 logical RAM bytes, or 524,256 bits. M20K packing and fit still need measurement. A 128 KiB slot adds 128 KiB of address-reserved DDR across two output leases. The physical slot bases can remain `0x00B40000` and `0x00F40000`. Their end-exclusive addresses at 128 KiB are `0x00B60000` and `0x00F60000`, below the active output windows' `0x00C00000` and `0x01000000` limits. A full-rate stream of maximum-size packets at 32 fps carries 4.194 MB/s of payload. Linux's aligned coherent DMA request grows to 131,136 bytes for a maximum-size fixture.

| P1 boundary | Required integration for the 128 KiB profile |
| --- | --- |
| AV1 range writer and frame assembly | Thread tile scratch from the P1 stripe instance to both range writers. A 16-bit tile length still holds up to 65,534. Set the frame OBU cap to 131,057, leaving 15 bytes for prefix OBUs. The existing 18-bit assembler length covers it. |
| AXI egress and codec completion | Set `prores_av1_egress_writer` to 131,072 and widen `count` and `done_bytes` to 18 bits, as exercised in the isolated replay. In `prores_av1_output_stage_shared`, extend the range check and widen `writer_bytes`, per-slot `length` and `done_bytes`. Widen `prores_two_slot_lane` `stage_bytes` and zero-extend it to the 32-bit result field. |
| Descriptor admission and lease | Change `prores_host_slot_lane.OutputBytes`, the exact `prores_two_slot_lane` descriptor capacity and the `frame_gate_two_slots` output window together. The descriptor capacity, completion length and host lease length are already 32 bits, with a 64-bit DDR address. |
| Native C2H | Raise the `hawkeye_dma_slot_reservation.OUTPUT_BYTES` grant bound and the `hawkeye_dma_c2h.MAX_RESULT` engine bound together. The lease length, C2H BAR length and host span fields are 32 bits. The marker offset is aligned to 32 bytes. |
| Linux profile and fixtures | Raise `HK_MAX_OUTPUT` in `hawkeye_paced_two_slot.h` and `HAWKEYE_PAYLOAD_MAX_C2H` in `hawkeye_payload_abi.h` for the matched profile. `hawkeye_paced_two_slot_linux.h` writes the 32-bit descriptor capacity at bit 130. `hawkeye_native_diag.c` allocates `ALIGN(output_bytes, 32) + 64` through `dma_alloc_coherent`, checks the fixture limit and sends a 32-bit host span. Retain marker and guard verification with a matching firmware fixture and driver. |

## Paired P1 decks and Linux profiles

`stage_p1_wide_av1.py` accepts the exact base `8ad1ec6d` or the progressive base `38815f42`. It stages separate fit and model projects along with matching Linux sources and a firmware fixture pinned to all six original Blackmagic ProRes LT packets and their q120 AV1 oracle. The base identity includes the changed RTL, Linux sources and fixture SHA-256. The profile declares `keyframe_policy=all-intra`. Both Linux drivers request random access for every ProRes picture, and their scheduler requires all fixture pictures and all AV1 completions to be keyframes.

The wide build advertises its ABI through the existing read-only C2H capability register at BAR0 `0x488`. The wide profile over `8ad1ec6d` advertises `0x00800001` and the progressive wide profile advertises `0x00800002`. Both encode 128 KiB in the high word. The released 64 KiB images advertise `1`. Directed tests use the staged kernel admission functions to reject both legacy/wide mismatch directions, a wrong capacity and the other wide variant. The frame gate models fence an exact-capacity result on both slot parities, reject a descriptor one byte over the limit and reject a result one byte over the limit.

```sh
stripe=loadouts/hawkeye/transcoder/av1/mode/stripe_quality
python3 "$stripe/stage_p1_wide_av1.py" "$P1_STRIPE" "$ORIGINAL_PACKETS" "$Q120_ORACLE" "$WIDE_PROFILE"
python3 "$stripe/test_p1_wide_av1_profile.py" "$LEGACY_P1_STRIPE" "$WIDE_PROFILE" \
  "$WIDE_PROFILE_TESTS" --verilator "$VERILATOR"
python3 "$stripe/replay_p1_wide_av1.py" "$WIDE_PROFILE" "$ORIGINAL_PACKETS" "$Q120_ORACLE" \
  "$WIDE_BOARD_MODEL" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

The progressive 128 KiB board-top model reproduced all **343,538** bytes from the six original Blackmagic pictures, with identical output from both AV1 decoders. The model accepted wide descriptors, verified that the BAR0 capability is read-only, and began consuming fenced stripes before each full scaler surface was available. At a 32 Hz modeled release cadence it delivered **31.900 fps** across the completion interval with **35.027 ms** worst release-to-host latency and **0/6** 50 ms misses. The original six camera packets fit within 64 KiB. The separate isolated replay exercised actual over-64-KiB AV1 egress and the exact 128 KiB boundary. [Progressive wide board model and edge-test receipt](p1-wide-profile-result.json)

Both matched Linux modules built against the local `7.0.0-44-generic` headers. The repository scheduler mock runs 19,200 repeated fixture pictures with the staged all-intra scheduler and verifies the old keyframe cadence is rejected. The actual module is a three-second diagnostic that checks every captured packet against its pinned firmware oracle. Routed timing, the physical board replay and the sustained capture still need qualification. [Profile staging and module receipt](p1-wide-profile-result.json)

The q118 candidate stages separately from the corrected progressive `6aa0d188` profile. Its source identity binds the tested 22×22 luma window, 10×10 chroma window, both range writer cuts, the exact six original Blackmagic packets and their q118 oracle. The oracle came from six SHA-verified P1 scaler surfaces in the standalone RTL model. Both decoders matched all output samples. These pictures scored **91.910 mean VMAF / 90.913 p05**, peaked at **61,480 bytes** and took at most **3,433,485 stripe cycles**, or **36.406 modeled fps**. The paired Linux module builds locally and validates the distinct firmware name and read-only `0x00800003` capability. [q118 staging and camera oracle receipt](p1-q118-profile-result.json)

The q118 board-top model for `c4fbc711` reproduced all **365,850** AV1 bytes from those six original Blackmagic ProRes LT packets. Dav1d and libaom decoded identical samples. With 32 Hz modeled releases, it delivered **31.907 fps** across completions with **34.578 ms** worst release-to-host latency and **0/6** 50 ms misses. The encoder began reading fenced stripes **16.534–17.013 ms** before each complete scaler surface. The replay verified the read-only C2H capability, and an injected bad H2C completion quarantined its slot and produced zero additional C2H posts. A separate frame gate test covered the 128 KiB boundary and rejected over-cap descriptors and results. Routed timing, physical performance and ten-second q118 quality qualification remain open. [q118 board-top replay and edge-test receipt](p1-q118-profile-result.json)

The `cb064258` child stages the packed transpose memory for the 16×16 and 32×32 transforms. Its board-top replay produced the same six packets, decoder hashes, transaction trace and timestamps as `c4fbc711`, including fault quarantine. The simulation therefore measures the same cadence and latency. Arria 10 memory utilization and routed timing remain open. [q118 transpose memory replay receipt](p1-q118-ram-replay-result.json)

The `b85a2c5f` child combines the packed transpose memory with the faster regular interval writer. Its board-top model reproduced the same **365,850 AV1 bytes** and both stock decoder hashes across the six original Blackmagic ProRes LT packets. At the 32 Hz offered cadence it measured **31.911 fps** across completions, **32.853 ms** worst release-to-host latency and **0/6** 50 ms deadline misses. The worst modeled latency decreased by **1.725 ms** from `cb064258`. The progressive stripe fence and H2C fault quarantine checks passed. Synthesized area, routed timing and physical latency remain open. [q118 RAM and regular interval replay receipt](p1-q118-ram-regular-board-result.json)

```sh
python3 "$stripe/capture_p1_q118_oracle.py" "$Q118_STRIPE_MODEL" "$Q118_PROBE_RECEIPT" \
  "$ORIGINAL_P1_SCALER_NV12" "$Q118_CAMERA_ORACLE" --ffmpeg "$FFMPEG"
python3 "$stripe/stage_p1_q118_av1.py" "$CORRECTED_WIDE_Q120_PROFILE" "$ORIGINAL_PACKETS" \
  "$Q118_CAMERA_ORACLE" "$Q118_WIDE_PROFILE"
python3 "$stripe/replay_p1_wide_av1.py" "$Q118_WIDE_PROFILE" "$ORIGINAL_PACKETS" \
  "$Q118_CAMERA_ORACLE/camera-q118.obu" "$Q118_BOARD_MODEL" \
  --oracle-receipt "$Q118_CAMERA_ORACLE/oracle.json" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 "$stripe/stage_p1_q118_ram.py" "$Q118_WIDE_PROFILE" "$Q118_RAM_PROFILE"
python3 "$stripe/replay_p1_wide_av1.py" "$Q118_RAM_PROFILE" "$ORIGINAL_PACKETS" \
  "$Q118_CAMERA_ORACLE/camera-q118.obu" "$Q118_RAM_BOARD_MODEL" \
  --oracle-receipt "$Q118_CAMERA_ORACLE/oracle.json" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 "$stripe/stage_p1_q118_ram_regular.py" "$Q118_RAM_PROFILE" "$Q118_RAM_REGULAR_PROFILE"
python3 "$stripe/replay_p1_wide_av1.py" "$Q118_RAM_REGULAR_PROFILE" "$ORIGINAL_PACKETS" \
  "$Q118_CAMERA_ORACLE/camera-q118.obu" "$Q118_RAM_REGULAR_BOARD_MODEL" \
  --oracle-receipt "$Q118_CAMERA_ORACLE/oracle.json" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

## Routed q118 block-RAM fit

The exact `cb064258` Arria 10 image assembled at 137,980 ALMs, 754 M20Ks and 546 DSPs. Global setup missed by 11.120 ns on the 125 MHz codec clock, 0.495 ns in Bank A and 0.201 ns in PCIe. Global hold was +0.015 ns. The longest path takes a tile request, calculates a byte address, and divides by 60 to recover the stripe RAM row and word. The next revision carries the original coordinates directly to the RAM address logic. The separate Bank A and PCIe endpoints remain in the fit audit. [Routed timing](../../../../../../benchmarks/hawkeye/blackmagic-lt-p1-q118-block-ram-fit.json) [Endpoints and resources](../../../../../../benchmarks/hawkeye/blackmagic-lt-p1-q118-block-ram-endpoints.json) [Named paths](../../../../../../benchmarks/hawkeye/blackmagic-lt-p1-q118-block-ram-named.json)

The `c011e7fa` child also addresses the two transport paths. The Bank A arbiter admits a new pair once a full write ring has retired its response. The C2H controller checks the original 32-bit command and uses an 18-bit remaining count for the admitted 128 KiB extent. Each nonterminal packet subtracts one 32-byte beat. The isolated replays preserve AW and W ownership, full-ring credit ordering, the maximum-size payload and its tail, the final host marker, and fault quarantine. [Exact transport control and candidate replay](p1-q118-transport-timing-result.json)

The exact child replay matched the `b85a2c5f` control across **60 original Blackmagic ProRes LT packets**, including original PTS/DTS, all 3,595,930 AV1 bytes, both stock decodes and the native completion timestamps. The FPGA scaler model exposed 17 stripe fences per picture and the AV1 encoder began reading before each complete surface. At a 32 Hz release cadence, the model measured **31.992 fps**, **32.964 ms** worst release-to-host and **0/60** 50 ms deadline misses. The post-run H2C bad-completion test isolated its slot and emitted zero extra payload writes. [Exact c011 continuity comparison](p1-q118-transport-sixty-continuity.json)

```sh
python3 "$stripe/stage_p1_transport_timing.py" "$Q118_COORDINATE_PROFILE" "$Q118_TRANSPORT_PROFILE"
python3 "$stripe/test_p1_transport_timing.py" "$Q118_COORDINATE_PROFILE" "$Q118_TRANSPORT_PROFILE" \
  "$FRESH_OUTPUT" --verilator "$VERILATOR"
python3 "$stripe/replay_p1_wide_av1.py" "$Q118_TRANSPORT_PROFILE" "$ORIGINAL_PACKETS_60" \
  "$Q118_CAMERA_ORACLE_60/camera-q118.obu" "$Q118_TRANSPORT_BOARD_MODEL_60" --sixty \
  --oracle-receipt "$Q118_CAMERA_ORACLE_60/oracle.json" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

## Sixty original Blackmagic q118 pictures

Use the first 60 unchanged ProRes packets and the verified 1080p NV12 capture from the joined FPGA decoder and scaler. The sixty-picture oracle checks the pinned packet and surface hashes, encodes the 60 distinct surfaces in the tested q118 stripe model and checks the first six output packets against the sealed camera oracle. The native board model then compares all 60 output packets and both stock decodes, and checks the original PTS and DTS at retirement while releasing work at 32 Hz. The commands use the `b85a2c5f` deck and preserve the profile's six-picture farm firmware. [Original camera packet and scaler preparation](../../../../tests/prores-lt-functional/README.md#sixty-distinct-hevc-pictures)

```sh
python3 "$stripe/capture_p1_q118_oracle.py" \
  "$Q118_REGULAR/av1_camera_bank_a_packet_tb-obj/Vav1_camera_bank_a_packet_tb" \
  "$Q118_REGULAR/result.json" "$SCALER_NV12_60" "$Q118_CAMERA_ORACLE_60" \
  --packets60 "$ORIGINAL_PACKETS_60" --ffmpeg "$FFMPEG"
python3 "$stripe/replay_p1_wide_av1.py" "$Q118_RAM_REGULAR_PROFILE" "$ORIGINAL_PACKETS_60" \
  "$Q118_CAMERA_ORACLE_60/camera-q118.obu" "$Q118_BOARD_MODEL_60" --sixty \
  --oracle-receipt "$Q118_CAMERA_ORACLE_60/oracle.json" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

The `d7a3a319` child forwards stripe, plane, local row, tile column and word from the NV12 source to the resident buffer. The read path uses those coordinates to select the stripe and avoids converting a byte address back into a row and column. In directed RTL, both tiles matched all **522,240 accepted word requests**, the held requests, bottom-edge padding, response timing and pixel samples against the original source. The exact 60-camera board model passed Verilator elaboration. Its runtime replay and routed timing remain open. [Direct-coordinate source and elaboration receipt](p1-q118-coordinate-result.json)

```sh
python3 "$stripe/stage_p1_stripe_coordinates.py" "$Q118_RAM_REGULAR_PROFILE" "$Q118_COORD_PROFILE"
python3 "$stripe/test_p1_stripe_coordinates.py" "$Q118_RAM_REGULAR_PROFILE" "$Q118_COORD_PROFILE" \
  "$Q118_COORD_SOURCE_TEST" --verilator "$VERILATOR"
python3 "$stripe/replay_p1_wide_av1.py" "$Q118_COORD_PROFILE" "$ORIGINAL_PACKETS_60" \
  "$Q118_CAMERA_ORACLE_60/camera-q118.obu" "$Q118_COORD_MODEL_60" --sixty \
  --oracle-receipt "$Q118_CAMERA_ORACLE_60/oracle.json" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

The selected q117 candidate maps four quantizer sites and the 23×23 luma retention window onto the exact `c011e7fa` deck. The source mapping pins that deck, the measured q117 standalone model receipt and each resulting RTL file. For a paired q117 image, generate the original camera AV1 oracle from the verified Blackmagic scaler surfaces, bind its packet lengths and hashes in q117 firmware and build the matched kernel profile. [q117 source mapping](p1-q117-c011-source-mapping.json)

```sh
python3 "$stripe/stage_p1_q117_rtl.py" "$Q118_TRANSPORT_PROFILE" "$Q117_PROFILE/result.json" "$Q117_RTL_STAGE"
python3 "$stripe/stage_p1_q117_rtl.py" "$Q118_TRANSPORT_PROFILE" "$Q116_PROFILE/result.json" "$Q116_RTL_STAGE" --qindex 116
```

The q116 overlay uses the same 23×23 luma and 10×10 chroma windows and the
measured short q116 probe. Its three standalone modules match the scored model
byte for byte. The integrated frame module retains the c011 coordinates and
wide packet interface. [q116 source mapping](p1-q116-c011-source-mapping.json)

## Complete original Blackmagic clip

The same paired q116 deck completed the 60-picture board-top control at **31.991 modeled fps**, with **33.332 ms** worst release-to-host and zero 50 ms deadline misses. All 60 original ProRes input hashes and ordered PTS/DTS matched the fixture. The encoded output and both stock decoder hashes matched the q116 oracle. [60-picture q116 board-top receipt](p1-q116-sixty-board-result.json)

Reuse the verified 135-picture `fixture.json` and `input.prores` from the all-original scaler replay, the paired q116 deck, and the complete q116 capture. The runner verifies the original compressed packet stream, every packet boundary and original timestamp, and the exact AV1 oracle. It reads both concatenated files directly. The modeled host presents the compressed ProRes packets and captures the encoded AV1 stream. Each picture must publish all 17 scaler stripe fences, retire through native C2H in order, and match the full AV1 capture and both stock decoder hashes.

```sh
python3 "$stripe/replay_p1_wide_av1.py" "$Q116_CANDIDATE" "$ORIGINAL_PACKET_FIXTURE" \
  "$Q116_FULL_AV1_CAPTURE" "$REPLAY_OUTPUT" --full-clip --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

The complete clip spans 4.5045 seconds. Mean VMAF is **92.586** and p05 is **91.767** against the verified 1080p scaler raster. The AV1 capture hash binds that score to the joined RTL result after byte and decode checks pass. `model-proof.json` records the expected values before the run. `result.json` records completed replay checks and measured timings. The board-top model uses modeled PCIe and DDR. Physical qualification requires a separate full capture from the card. [Original scaler receipt](../../../../tests/prores-lt-functional/blackmagic-all-135-scaler.json) [Full q116 quality receipt](p1-q116-blackmagic-all135-quality.json)

## q116 coefficient timing cut

The routed q116 control missed 125 MHz setup by 5.567 ns from coefficient neighbor RAM to a tile writer's CDF seed. The coefficient stage already captures the stencil read and its coordinates together. The timing candidate adds a one-entry token register between context formation and CDF addressing. It holds the complete token under backpressure and can accept its replacement on the same edge that the CDF consumes it. Each tile also uses a synchronous seed ROM at the existing CDF read boundary. Block retirement waits for both stages to drain.

The directed writer test compares 16,320 coefficient intervals and every emitted byte in each case. It covers same-edge refill, producer and consumer stalls, adaptive CDF updates, reset during a partially written block and carry into preceding bytes. The four-picture mixer check includes the original worst-case picture at its original memory and jitter phase. Exact packets and both stock decodes match. The cut adds 402–404 modeled cycles per picture and leaves 11,509 cycles of margin at 32 Hz on the slowest of these four pictures. With the PCIe and Bank A changes included, the six-picture board-top check matched all encoded bytes and both stock decoders at 31.913 modeled fps, with 33.298 ms maximum release-to-host latency and zero misses. [Exact RTL receipts](p1-q116-coeff-timing-model-result.json)

The combined coefficient and transport model also completed all 135 original pictures at 31.987 modeled fps, with 34.583 ms maximum release-to-host latency and zero 50 ms misses. It reproduced every encoded byte and both decoder hashes. The same capture yields **90.765 mean VMAF and 89.876 p05** against independent ProRes decode and Lanczos scaling. The model observed 2,295 scaler stripe fences and confirmed that an injected bad DMA completion quarantined its slot. [Full board-model receipt](p1-q116-coeff-timing-full135-model-result.json)

Both tiles passed all four routed timing corners on the two new coefficient arcs. The worst setup slack was +0.467 ns from the context RAM to the token register and +0.686 ns from the token to the seed ROM. TimeQuest found no direct RAM-to-seed path. The design used 133,184 ALMs, 764 RAM blocks and 534 DSP blocks. Full-image setup still failed at the luma inverse DCT (−2.482 ns), Bank A (−0.344 ns) and PCIe RX capture (−0.278 ns), so this fitted image remained a timing diagnostic. [Exact routed receipt](p1-q116-coeff-routed-result.json)

Quartus warning 127004 reports the 2,048-row MIF header against the ROM's 1,088-row logical depth. Both checked builds generate the same binary MIF, with each of the 1,088 initialized words identical to the original CDF table. Both tile ROMs use that file. Verilator exercised all 8,192 size, plane, event and context combinations at the quantizer-bucket endpoints and verified 2,400 admitted reads within rows 0–1087. Quartus truncates the uninitialized padding at addresses 1088–2047. [Seed image and address audit](p1-q116-seed-rom-image-result.json)

```sh
python3 "$stripe/audit_p1_q116_seed_rom.py" "$Q116_FIT_PROJECT" "$Q116_COMPILE_LOG"
python3 "$stripe/stage_p1_q116_coeff_timing.py" "$Q116_CANDIDATE" "$TIMING_CANDIDATE" --transport
python3 "$stripe/test_p1_q116_coeff_timing.py" "$Q116_CANDIDATE" "$TIMING_CANDIDATE" "$COEFFICIENT_TEST" \
  --verilator "$VERILATOR"
python3 "$stripe/replay_q116_coeff_timing_mixer.py" "$TIMING_CANDIDATE" "$MIXER_NV12" "$Q116_MIXER_AV1" \
  "$MIXER_TEST" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

The inverse transform successor registers source selection, the signed DSP sum and the rounded or clipped writeback. It interleaves four independent vectors in one butterfly datapath and carries each vector slot through all three stages. The transpose RAM prefetches the next vector during input loading and drains completed vectors in order. The directed test compares 256,000 intermediate values with the original RTL and 327,680 final pixels with libaom. Worst unstalled cycles fall from 464 to 456 for 16×16 and from 1,312 to 1,296 for 32×32. The four hard mixer pictures reproduce the original AV1 packets and both stock decodes. The worst of the four took 3,884,878 cycles, leaving 21,372 cycles of margin at 32 Hz. The supplemental IDCT timing script checks both luma tiles at all four corners. The current IDCT evidence comes from RTL simulation. [Directed and mixer results](p1-q116-idct-model-result.json)

```sh
python3 "$stripe/stage_p1_q116_coeff_timing.py" "$Q116_CANDIDATE" "$IDCT_CANDIDATE" --transport --inverse-transform
python3 "$stripe/test_p1_q116_idct.py" "$Q116_CANDIDATE/fit-project" "$IDCT_TEST" \
  --verilator "$VERILATOR" --libaom "$LIBAOM_STATIC"
quartus_sta -t "$stripe/audit_p1_idct_timing.tcl" hawkeye_prores_av1_fit "$IDCT_TIMING_REPORTS"
```

Use `--frames 300` to check the complete mixer sequence. After routing, `audit_p1_coeff_timing.tcl` checks each tile's context-RAM-to-token and token-to-seed paths at all four corners. Pair this audit with the global, Bank A and PCIe checks before considering the candidate for the board.

### q116 Bank A command capture and HIP placement follow-ups

The combined q116 fit had −0.240 ns setup from the Bank A reset anchor through `a_memory_ready` to the 321-bit native command queue head enable. A separate candidate uses parity storage and lets a free bank sample its payload before the push publishes it. The existing push and pop conditions retain the original transaction timing. The exact q116 directed comparison matched 4,077 cycles, 1,528 retirements, 582 simultaneous pushes and pops, and 23 nonempty resets. Compare the routed bank write enables and command output mux in the next build. [Directed receipt](p1-q116-command-capture-directed.json) [Staged command capture](p1-q116-command-capture-staged.json)

The worst direct HIP capture was −0.278 ns at `pcie|application|rx_sample[153]`. The separate fit-only retune requests periphery-to-core placement optimization for 27 measured fabric captures, including the canonical targets of fitted replicas. It releases the failed `rx_sample[105]` fixed site and keeps the other fixed assignments. Three generated HIP endpoints still appear in the original failure list. Check all current PCIe setup and hold paths after routing. [Staged HIP retune](p1-q116-hip-retune-staged.json)

```sh
python3 "$stripe/stage_q116_physical_transport.py" compare-command "$Q116_CAMPAIGN" \
  "$Q116_COMMAND_COMPARE" --verilator "$VERILATOR"
python3 "$stripe/stage_q116_physical_transport.py" stage-command "$Q116_CAMPAIGN" \
  "$Q116_COMMAND_CAPTURE" "$Q116_COMMAND_COMPARE/result.json"
python3 "$stripe/stage_q116_physical_transport.py" stage-hip "$Q116_CAMPAIGN" "$Q116_HIP_RETUNE"
```

### Combined inverse-transform and transport fit

The successor combines the inverse-transform pipeline, the Bank A native command and write-response buffers, the readback comparator operand registers, and the measured PCIe retune. The paired fit and model contain the same RTL. The fit QSF adds the PCIe assignments. The six-picture replay matched the original compressed input, every scaler fence, AV1 packets and both decoder hashes at **31.898 modeled fps**. The hardest mixer frame retained **21,372 cycles** of margin at 32 Hz. [Combined model and paired source inventory](p1-q116-idct-transport-model-result.json)

The 17×14 multiplier-port variant preserves the transform stage schedule and exact signed arithmetic. Stage it from the paired 20-bit control so the width proof can bind the original input clip, cosine table, saturating butterfly and scale shifts. Both multiplier operands can fit in the Arria 10 dual-multiply adder mode. The fitted DSP mode and timing reports determine the physical result. [Signed-width proof and replay](p1-q116-idct-width-result.json)

Analysis & Synthesis reports 96 inverse DCT DSP blocks, down from 192 in the first coefficient cut. Each luma engine uses 32 and each chroma engine uses 16. The project gained 96 sum-of-two 18×18 entries and removed 192 independent 27×27 entries. All 192 individual inverse multiplication rows use 17×14 inputs with 31-bit products. [Synthesis DSP receipt](p1-q116-idct-narrow-synth-result.json)

The narrow inverse DCT profile completed the identical 135-picture Blackmagic capture at 31.987 modeled fps with 34.608 ms worst release-to-host latency and zero misses. Its complete AV1 stream and both decoded hashes matched the original quality capture at **90.765 mean VMAF / 89.876 p05** against the independent Lanczos reference. The physical fit used 134,752 ALMs, 764 RAM blocks and 438 DSPs. Global timing still failed in the forward transform, Bank A PHY and PCIe capture. The inverse-specific audit reached four checks before the packed DSP output required further TimeQuest binding. [Full model receipt](p1-q116-idct-narrow-full135-model-result.json) [Original quality result](p1-q116-blackmagic-end-to-end-quality.json) [Routed evidence](p1-q116-idct-narrow-routed-result.json)

The inverse DSP inventory binds the exact preparation and frozen Fitter and TimeQuest reports to the routed receipt. It records the 96 packed DSP macros, their input-register fields and their logical `result_sum` output fields. Run the opt-in probe on the existing routed database to enumerate actual timing register names and check both directed setup arcs at the slow 100 °C corner. The probe reports unresolved lanes and emits a fitted alias only when that register has paths from the operand stage and to the coefficient state. The four-corner inverse audit remains the signoff gate.

The shared packed candidate's Fitter Plan maps 96 forward and 96 inverse lanes to the sum-of-two multiplier mode. Every forward chroma lane packs `result_sum[11..32]`. Forward luma and both inverse planes pack `result_sum[11..31]`. The planning inventory records its source and report hashes and uses separate planning TSVs for each direction. A frozen routed inventory regenerates the macro candidates from the final Fitter report. Supply only actual TimeQuest register names to the optional alias input of either four-corner audit. The routed probe confirms the two explicit stage connections before reporting an alias. [Packed transform plan evidence](p1-q116-shared-transform-pack-plan-result.json)

```sh
python3 "$stripe/inventory_p1_idct_dsp_binding.py" "$NARROW_IDCT/paired/fit-project" \
  "$stripe/p1-q116-idct-narrow-routed-result.json" "$IDCT_DSP_INVENTORY"
quartus_sta -t "$stripe/probe_p1_idct_dsp_binding.tcl" hawkeye_prores_av1_fit \
  "$IDCT_DSP_INVENTORY/macro-candidates.tsv" "$IDCT_DSP_PROBE_REPORTS"
python3 "$stripe/inventory_p1_idct_dsp_binding.py" "$PACKED_PAIRED/fit-project" \
  "$PACKED_PAIRED/profile.json" "$PACKED_DSP_PLAN" --plan --transform both
```

```sh
tests=loadouts/hawkeye/tests/prores-lt-functional/p1-readback
python3 "$stripe/stage_q116_idct_transport.py" "$Q116_CAMPAIGN" "$WIDE_IDCT/paired" \
  "$tests/bank-a-b-response-timing-model.json" "$tests/bank-a-readback-timing-model.json" \
  "$stripe/p1-q116-command-capture-directed.json"
python3 "$stripe/stage_q116_idct_transport.py" "$Q116_CAMPAIGN" "$NARROW_IDCT/paired" \
  "$tests/bank-a-b-response-timing-model.json" "$tests/bank-a-readback-timing-model.json" \
  "$stripe/p1-q116-command-capture-directed.json" --narrow-from "$WIDE_IDCT/paired"
python3 "$stripe/replay_p1_wide_av1.py" "$NARROW_IDCT/paired" "$CAMERA_PACKETS" "$CAMERA_SIX_AV1" \
  "$NARROW_IDCT/six" --oracle-receipt "$CAMERA_SIX_ORACLE" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 "$stripe/replay_q116_coeff_timing_mixer.py" "$NARROW_IDCT/paired" "$MIXER_NV12" "$Q116_MIXER_AV1" \
  "$NARROW_IDCT/mixer-four" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
bash "$stripe/run_q116_idct_signoff.sh" "$NARROW_IDCT"
```

Run the signoff from a campaign directory under the mounted Quartus workspace. The runner checks both same-base model receipts before acquiring the Arria 10 build guard and runs global timing plus dedicated Bank A, PCIe, coefficient and inverse-DCT audits. Use the native farm packager only after the same image passes timing.

The routed `da58770e` HIP census includes 26 failing rows at the BAR application's data capture, 28 at the bulk DMA data capture, and one at the BAR application's receive-error capture. Both data banks sample the same HIP data on the same clock edge. The successor shares a single 256-bit capture in the PCIe wrapper and retains each consumer's original control capture edge. The exact original, shared, and default implementations matched across **366 clock cycles**, including 180 back-to-back receives, 72 errored packets, 96 split beats, resets and link loss, 41 BAR writes, and stalled transmit completions. The shared register has `preserve` and `dont_replicate` attributes. The joined six-picture board-top replay matched all original Blackmagic packets, scaler fences, encoded bytes and both decoded rasters at **31.898 modeled fps**. Fitted placement and direct HIP and downstream timing remain open. [Directed native comparison](p1-q116-shared-hip-rx-directed.json) · [Joined replay](p1-q116-shared-routed-model-result.json)

The fit deck replaces 33 former receive data assignments with periphery optimization for all 256 shared bits and the receive-error qualifier. Bits 67 and 103 reuse the former application's verified positive sites for the same raw HIP bits. The audit checks 40 shared data bits individually at four corners, including those with failures on the earlier fit and those with fixed sites. It verifies each physical HIP data port and captures any replicas and every negative related-clock path. [Shared HIP fit preparation](p1-q116-shared-hip-rx-fit-preparation.json)

```sh
python3 "$stripe/stage_q116_shared_hip_rx.py" "$NARROW_IDCT/paired" "$SHARED_HIP_SOURCE"
python3 "$stripe/test_q116_shared_hip_rx.py" "$NARROW_IDCT/paired" "$SHARED_HIP_COMPARE" \
  --verilator "$VERILATOR"
python3 "$stripe/stage_q116_shared_hip_rx.py" "$NARROW_IDCT/paired" "$SHARED_HIP_FIT" \
  --signoff "$NARROW_IDCT/signoff/p1" --fit-qsf "$BANK_A_PHY_FIT_QSF"
python3 loadouts/hawkeye/tests/prores-lt-functional/test_shared_hip_audit.py
```

Compose the selected codec and transport changes with the measured Bank A PHY placement. Run the six-picture native model and four-picture mixer replay on that new pair before fitting. The mixer checks the actual hashed transform source overrides, including the pixel wrapper when enabling narrower forward DSP ports.

```sh
python3 "$stripe/stage_q116_routed_followup.py" "$NARROW_IDCT/paired" "$BANK_A_PHY_OVERLAY" \
  "$SHARED_Q116/paired" --shared-hip-signoff "$NARROW_IDCT/signoff/p1"
python3 "$stripe/replay_p1_wide_av1.py" "$SHARED_Q116/paired" "$CAMERA_PACKETS" "$CAMERA_SIX_AV1" \
  "$SHARED_Q116/six" --oracle-receipt "$CAMERA_SIX_ORACLE" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 "$stripe/replay_q116_coeff_timing_mixer.py" "$SHARED_Q116/paired" "$MIXER_NV12" "$Q116_MIXER_AV1" \
  "$SHARED_Q116/mixer-four" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
bash "$stripe/run_q116_idct_signoff.sh" "$SHARED_Q116"
```

Use `--forward-width "$WIDTH_PROOF_PAIR" "$WIDTH_MIXER/width-result.json"` on the composer to select the proved 18×15 pixel wrapper and repeat both paired replays. [Forward width proof](q116-fdct-width-proof.md)

Stage the quantizer, scan, H2C header and HMC launch changes from the routed packed pair. The quantizer captures the quotient product before rounding and registers the unsigned result before applying its sign. This adds two latency stages while allowing a new four-coefficient group every clock. The existing libaom differential checked **65,536 coefficients** at both supported transform sizes, including signed extremes and output backpressure. The other cuts retain the witnessed scan keys and the existing H2C payload publication edge, and preserve calibration withdrawal and reset at the DDR launch. [Quantizer model](p1-q116-quantizer-pipeline-directed.json) · [Scan replay](p1-q116-scan-best-key-model-result.json) · [H2C completion replay](p1-q116-h2c-completion-capture-directed.json)

```sh
python3 "$stripe/stage_q116_postroute.py" "$PACKED_Q116/paired" "$RETIME_Q116/paired"
python3 "$stripe/replay_p1_wide_av1.py" "$RETIME_Q116/paired" "$CAMERA_PACKETS" "$CAMERA_SIX_AV1" \
  "$RETIME_Q116/six" --oracle-receipt "$CAMERA_SIX_ORACLE" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 "$stripe/replay_q116_coeff_timing_mixer.py" "$RETIME_Q116/paired" "$MIXER_NV12" "$Q116_MIXER_AV1" \
  "$RETIME_Q116/mixer-four" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
bash "$stripe/run_q116_idct_signoff.sh" "$RETIME_Q116"
```

The optional fourth register separates whole-vector slot selection from stage-dependent routing across lanes. It carries the slot and stage alongside the vector, writes back three clocks after selecting the slot and selects that slot again on the fourth clock. It preserves one issue per clock and the signed 17×14 DSP ports. RTL replay matched all 256,000 stage values and 327,680 libaom pixels. One extra clock per four-vector group brings unstalled square latency back to 464 cycles at 16×16 and 1,312 at 32×32. Routed timing remains unmeasured for this fallback. [Directed fallback receipt](p1-q116-idct-four-register-model-result.json)

```sh
python3 "$stripe/stage_q116_idct_four_register.py" "$NARROW_IDCT/paired/fit-project" "$FOUR_REGISTER_RTL"
python3 "$stripe/test_p1_q116_idct.py" "$NARROW_IDCT/paired/fit-project" "$FOUR_REGISTER_TEST" \
  --four-register --verilator "$VERILATOR" --libaom "$LIBAOM_STATIC"
```

The separate forward DCT profile applies the same four-vector issue schedule to the path that limited the narrow fit. It registers vector selection, lane and cosine selection, signed DSP sum, and writeback. Each vector carries its own cosine mode, including the 16-point column pass. The directed replay matched 256,000 intermediate values, 332,800 libaom forward coefficients and 327,680 inverse pixels. Forward block latency stayed at 464 cycles for 16×16 and 1,312 for 32×32. The narrow inverse butterfly source and its block latency are identical to the control. The four hard mixer pictures matched every byte, both decoders and every original release-cycle count. The worst picture retained 21,372 cycles of margin at 32 Hz. Routed timing remains unmeasured for this forward successor. [Exact staged model receipt](p1-q116-fdct-timing-model-result.json)

```sh
python3 "$stripe/stage_q116_fdct_timing.py" "$NARROW_IDCT/paired" "$FORWARD_DCT/paired"
python3 "$stripe/test_q116_fdct_timing.py" "$NARROW_IDCT/paired/fit-project" "$FORWARD_DCT/directed" \
  --verilator "$VERILATOR" --libaom "$LIBAOM_STATIC"
python3 "$stripe/replay_q116_coeff_timing_mixer.py" "$FORWARD_DCT/paired" "$MIXER_NV12" "$Q116_MIXER_AV1" \
  "$FORWARD_DCT/mixer-four" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

The supplemental forward audit checks eight registered boundaries for luma and chroma on both tiles. It includes the tile 1 chroma butterfly that limited the previous fit. It reports the worst setup and hold arc in every group at each of the four 125 MHz codec timing corners. It also checks for an uncut path from the issue registers to the DSP sum or coefficient state. `nodes.tsv` records the matched registers and `paths.tsv` records any missing paths or negative slack.

The logical operand and sum names come from the forward RTL. DSP packing can give those registers primitive aliases. Use the exact fitted TimeQuest register names and the Fitter's packing evidence to supply the optional tab-separated file with columns `scope`, `role`, and `node`. Valid scopes range from `tile0-luma` through `tile1-chroma` and the roles are `operands` and `sum`. Every supplied alias must bind within its stated scope. Missing bindings or paths fail the audit. The offline fixture exercises the binding rules and failure cases. Physical alias binding requires the fitted successor.

```sh
tclsh "$stripe/test_audit_p1_fdct_timing.tcl"
quartus_sta -t "$stripe/audit_p1_fdct_timing.tcl" hawkeye_prores_av1_fit "$FORWARD_DCT_TIMING_REPORTS"
```

The combined 18×15 forward and 17×14 inverse transform fit used 137,090 ALMs, 764 M20Ks and 342 DSPs. The worst codec setup slack improved from −2.439 to −1.753 ns. The routed report identifies new critical paths in quantization and the chroma scan. Four clock groups still failed setup, and the supplemental transform audits still require fitted DSP name binding. [Combined routed result](p1-q116-shared-packed-routed-result.json)

The opt-in scan change selects the highest nonzero lane in each four-coefficient group and compares its zigzag key with a registered best key. This removes the serial key recomputation and compares from the feedback path. The 16×16 and 32×32 models matched the original input and output cycles, exact reverse libaom scan order, and block metadata across 28 blocks. The test checked 9,183 delivered coefficients, including 7,572 zeros, and 2,670 stall cycles. It also covered simultaneous nonzeros on the same diagonal, all lane masks, and malformed blocks. Routed timing remains unmeasured for this change. [Scan model result](p1-q116-scan-best-key-model-result.json)

```sh
python3 "$stripe/stage_q116_scan_best_key.py" "$SHARED_PACKED/paired" "$SCAN_TEST" \
  --libaom-source "$LIBAOM_SOURCE" --verilator "$VERILATOR"
```

### q116 Level 4.1 High tier

The original 1080p sequence header advertises Level 4.0 Main tier, whose Main-profile decoder model uses 12 Mb/s. At 32 pictures/s, the complete Blackmagic capture averages 16.627 Mb/s and the held-out mixer capture averages 21.325 Mb/s. The decoder model reproduces underflow at 89 of 135 Blackmagic access points and 270 of 300 mixer access points. Level 4.1 High tier uses 50 Mb/s. That covers both measured streams and the 33.554 Mb/s envelope from a full 128 KiB packet on each 32 Hz release. [AV1 profiles and levels](https://github.com/AOMediaCodec/av1-spec/blob/master/annex.a.levels.md) · [Decoder model](https://github.com/AOMediaCodec/av1-spec/blob/master/annex.e.decoder.model.md)

The new packet prefix changes only the sequence level and tier bits. The directed RTL test preserved all 435 complete Frame OBUs, output stall behavior and both stock decoder hashes. With externally supplied constant picture cadence, the all-key resource-availability check passes from every access point at 30000/1001, 32 and 40 pictures/s. At 32 pictures/s, peak smoothing-buffer use is 21.318 Mbits for Blackmagic and 25.599 Mbits for the mixer, against a 50 Mbit limit. The 40 pictures/s check measures bitstream capacity. The fit and board must establish encoder throughput independently. The container or application supplies timing information for the raw OBU stream. [Prefix, decoder, and buffer results](p1-q116-level41-high-prefix-result.json)

The composer stages a separate fit/model pair and patches only the proved prefix in the six-picture oracle and its host fixture. The native six and hard mixer four runners must generate fresh receipts for the new base before launching signoff.

On the resulting `a43436fe` pair, six original Blackmagic pictures matched all 102 modeled scaler stripe fences, all encoded bytes against the new oracle and both decoder hashes. Modeled delivery was **31.901 fps** with **33.295 ms** worst release-to-host latency and zero 50 ms misses. The four hard mixer pictures preserved their cycle counts, with **19,331 cycles** of margin at 32 Hz. The exact host module compiled on the farm without loading it. [Paired model and host build results](p1-q116-level41-high-paired-model-result.json)

```sh
python3 "$stripe/compose_q116_level41_high.py" "$RETIME_Q116/paired" \
  "$RETIME_Q116/six/capture.obu" "$RETIME_Q116/six/result.json" "$LEVEL41_Q116"
python3 "$stripe/replay_p1_wide_av1.py" "$LEVEL41_Q116/paired" "$CAMERA_PACKETS" \
  "$LEVEL41_Q116/oracles/camera-six.obu" "$LEVEL41_Q116/six" \
  --oracle-receipt "$LEVEL41_Q116/oracles/camera-six.json" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 "$stripe/replay_q116_coeff_timing_mixer.py" "$LEVEL41_Q116/paired" "$MIXER_NV12" \
  "$Q116_MIXER_AV1" "$LEVEL41_Q116/mixer-four" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

The full-camera runner takes the original pinned q116 OBU and derives the Level 4.1 High oracle. It checks every original compressed packet and PTS/DTS pair against the joined decoder, scaler and encoder replay. The sealer binds the new capture to the original Lanczos and encoder-only VMAF measurements through identical decoded I420 hashes and source presentation timestamps.

The complete original **135-picture, 4.5045-second** Blackmagic clip delivered **31.987 modeled fps** at 32 Hz, with **34.594 ms** worst release-to-host latency and no 50 ms misses. All 2,295 modeled scaler fences and both stock decoder hashes matched. The decoded pixels preserve **90.765 mean VMAF / 89.876 p05** against the independently scaled Lanczos reference and **92.586 / 91.767** against the FPGA scaler reference. Every release, completion and stripe fence timestamp agrees with the prior q116 model. Routed timing and physical-board measurements remain open. [Full model and quality receipt](p1-q116-level41-high-full135-model-result.json)

```sh
python3 "$stripe/replay_p1_wide_av1.py" "$LEVEL41_Q116/paired" "$ORIGINAL_FULL135_PACKETS" \
  "$ORIGINAL_FULL135_Q116_OBU" "$LEVEL41_Q116/native-prepare-full135" --full-clip --prepare-only
python3 "$stripe/replay_p1_wide_av1.py" "$LEVEL41_Q116/paired" "$ORIGINAL_FULL135_PACKETS" \
  "$ORIGINAL_FULL135_Q116_OBU" "$LEVEL41_Q116/full135" --full-clip --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 "$stripe/seal_q116_level41_full135.py" "$LEVEL41_Q116" "$ORIGINAL_FULL135_PACKETS" \
  "$ORIGINAL_BLACKMAGIC_MOV" "$LEVEL41_Q116/full135/quality-bound-result.json"
```

For the sustained host preparation, put `p1-q116-sixty-oracle.json` at `$OPENING_SIXTY_ORACLE/oracle.json`. The builder checks the completed 135-picture ledger, derives the exact opening sixty from the actual capture, and independently decodes that opening group. It records the model's measured opening-sixty timing and configures the subsequent 600-second hardware run.

```sh
python3 "$stripe/../../../bench/prepare_q118_sustained_campaign.py" "$LEVEL41_Q116/paired" \
  "$CAMERA_PACKETS_60" "$OPENING_SIXTY_ORACLE" "$LEVEL41_Q116/full135" "$LEVEL41_Q116/farm-smoke/host" \
  "$LEVEL41_Q116/sustained" --full-clip-source "$ORIGINAL_FULL135_PACKETS" --qindex 116 --ffmpeg "$FFMPEG"
```

Stage the separate full-clip hardware host from the completed paired model and same-base six-picture pilot. `--linked-inputs` reuses the original split ProRes packet files after checking every digest against the concatenated camera capture. The firmware contains those original input bytes and the actual high-tier model outputs.

The checked local preparation produced a 241,250,063-byte full-clip firmware and a separate 107,070,702-byte sustained-group firmware. The sustained group uses the actual opening sixty pictures at **31.991 modeled fps** and a **33.333 ms** peak latency. The 600-second host schedule configures the later sustained board test. [Local host and firmware readiness](p1-q116-level41-high-full135-host-readiness.json)

```sh
jq '[.encoded_packets[].bytes]' "$LEVEL41_Q116/full135/quality-bound-result.json" \
  > "$LEVEL41_Q116/full135/physical-encoded-sizes.json"
python3 "$stripe/../../../bench/prepare_full_camera_native.py" "$ORIGINAL_FULL135_PACKETS" \
  "$LEVEL41_Q116/paired/model-project" "$LEVEL41_Q116/full135/result.json" \
  "$LEVEL41_Q116/farm-smoke/host" "$LEVEL41_Q116/physical-full135" \
  --encoded "$LEVEL41_Q116/full135/capture.obu" --encoded-sizes "$LEVEL41_Q116/full135/physical-encoded-sizes.json" \
  --linked-inputs "$SPLIT_ORIGINAL_FULL135_PACKETS"
```

### Bank A writer row-slot timing experiment

The `a43436fe` codec setup path from the writer's `stage_line[0]` to tile 1 chroma `saved_x[3]` measured −1.647 ns. The launch bit drove 2,369 routed endpoints. The path passed through the row collision logic, stripe-fence revocation and the encoder launch enable.

This candidate predecodes the 12 row slots and registers each bank's address and byte with the accepted column. Each row slot checks its collision before the selected result contributes to the writer abort. The comparison matched the original writer, its publication handshakes and every fence bit for 2,296,281 cycles with 222,204 input stalls. It checked 194,400 aligned writes, all 17 successful fences and eight fault cases. A late bad write response revoked 16 visible fences in the same cycle. The writer adds zero cycles in the directed model. [Writer and fence model receipt](p1-q116-fence-row-slots-model-result.json)

```sh
python3 "$stripe/stage_q116_fence_row_slots.py" "$LEVEL41_Q116/paired" "$ROW_SLOT_MODEL" \
  --verilator "$VERILATOR"
```

The paired `e0494d26` deck combines the writer cut, the H2C error boundary and independent Bank A return storage. It also targets the six measured HIP status captures for periphery placement. The joined board-top model matched all six original camera packets, both downstream decoders and the expected AV1 bitstream at **31.901 modeled fps**. The four-picture mixer model matched the original AV1 packets with **19,331 clocks** of margin against the 32 Hz slot. The six-picture host module compiled against the farm's running kernel. [H2C fault proof](p1-q116-h2c-reject-directed.json) · [Paired staging](stage_q116_local_fences.py) · [Six- and four-picture receipts](p1-q116-local-fences-model-result.json) · [Unprivileged farm module build](p1-q116-local-fences-farm-smoke-build.json)

The exact full-clip model matches all **135** original Blackmagic pictures, both stock decoders and every one of the parent's **2,295** scaler fence timestamps. It delivers **31.987 modeled fps** at the 32 Hz offer, with **34.594 ms** maximum release-to-host latency and zero 50 ms misses. The identical decoded output binds to **90.765 mean / 89.876 p05 VMAF** against independent Lanczos scaling. Local host fixtures are staged for all 135 pictures and the ten-minute schedule of 19,200 releases. [Full-clip model and quality](p1-q116-local-fences-full135-model-result.json) · [Local host preparation](p1-q116-local-fences-full135-host-readiness.json)

```sh
python3 "$stripe/stage_q116_local_fences.py" "$LEVEL41_Q116/paired" "$LOCAL_FENCES_Q116/paired"
python3 "$stripe/replay_p1_wide_av1.py" "$LOCAL_FENCES_Q116/paired" "$ORIGINAL_FULL135_PACKETS" \
  "$ORIGINAL_FULL135_Q116_OBU" "$LOCAL_FENCES_Q116/native-prepare-full135" --full-clip --prepare-only
python3 "$stripe/replay_p1_wide_av1.py" "$LOCAL_FENCES_Q116/paired" "$ORIGINAL_FULL135_PACKETS" \
  "$ORIGINAL_FULL135_Q116_OBU" "$LOCAL_FENCES_Q116/full135" --full-clip --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 "$stripe/seal_q116_level41_full135.py" "$LOCAL_FENCES_Q116" "$ORIGINAL_FULL135_PACKETS" \
  "$ORIGINAL_BLACKMAGIC_MOV" "$LOCAL_FENCES_Q116/full135/quality-bound-result.json" \
  --local-fence-control "$LEVEL41_Q116/full135/result.json"
```

The routed `e0494d26` image uses **138,034 ALMs**, **764 M20Ks** and **342 DSPs**. Codec setup misses by **2.079 ns** from the new writer slot register through abort and fence logic to a tile border write enable. Bank A user setup misses by **1.018 ns** through native queue reset release, and PCIe setup misses by **0.338 ns** on the direct HIP speed capture. The assembly is outside hardware admission. [Routed timing and resources](p1-q116-local-fences-routed-result.json)

The next candidate registers the private packet start and captures its frame parameters together. The first stripe may begin filling as soon as its existing fence allows. This gives the encoder a local launch register and keeps raw writer control on the source side of the new boundary. [Registered initialization source](stage_q116_registered_packet_start.py)

The separate packet-start model preserves all six original AV1 packets and the timestamps of every completion and **102** scaler fences. The combined `f49cd40b` deck adds the private Bank A reset release, registered readback tag and masked comparison, and shared EOP and BAR0 captures. The six-picture result matches the original submitted packets, AV1 bytes and both stock decoders at **31.900 modeled fps**, with **33.336 ms** maximum release-to-host and zero 50 ms misses. Per-picture completion moves by **35–43 µs**. [Packet-start model](p1-q116-registered-packet-start-six-model.json) · [Composed six-picture model](p1-q116-local-control-composition-six-model.json)

```sh
python3 "$stripe/compose_q116_local_controls.py" "$LOCAL_FENCES_Q116" "$LOCAL_CONTROLS_Q116/paired"
python3 "$stripe/replay_p1_wide_av1.py" "$LOCAL_CONTROLS_Q116/paired" "$CAMERA_PACKETS" \
  "$LOCAL_FENCES_Q116/oracles/camera-six.obu" "$LOCAL_CONTROLS_Q116/six" \
  --oracle-receipt "$LOCAL_FENCES_Q116/oracles/camera-six.json" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
bash "$stripe/run_q116_local_controls_fit.sh" "$LOCAL_CONTROLS_Q116"
```

The fit retains the positive EOP donor site and audits its exact HIP port on the shared capture. The named Bank A audit checks the tag prefetch, operand capture, byte comparison and group reduction. A separate codec audit checks both sides of the packet-start boundary and searches for a direct writer-to-border bypass at each corner. The exact six-picture module compiled against the farm's running kernel. [Farm smoke module build](p1-q116-local-control-composition-farm-smoke-build.json)

The composed `f49cd40b` source completed the unchanged 135-picture camera replay and all 2,295 scaler fences at **31.987 modeled fps**. Maximum release-to-host latency was **34.635 ms**, with zero 50 ms misses. The captured bytes, independently decoded pixels and source timestamps bind the **90.765 mean / 89.876 p05** Lanczos VMAF. The sealer checks the testbench's compressed upload and observed PCIe TX capture and records source hashes for the intervening decoder, scaler and AV1 stages. [Full modeled replay and data-path proof](p1-q116-local-control-composition-full135-model-result.json)

Its packet-start setup minima were **+0.252 ns** into the local token and **+1.769 ns** from the token to the border registers. Both passed setup and hold at four corners, with no direct writer-to-border path. The new worst codec path is **−0.763 ns** into the tile 1 chroma forward-transform storage. Remaining Bank A read-address and direct PCIe valid setup misses are **−0.057 ns** and **−0.091 ns**. [Fitted paths and resource use](p1-q116-local-control-composition-routed-paths.json)

The successor separates the chroma residual capture, native Bank A read-address carry, and HIP valid/reset gate. The Bank A change computes the donor offset's high sign bits independently of the lower decrement while preserving the existing underflow result. The PCIe consumer combines two sampled bits, keeping the same valid edge. The isolated comparison passed all **13,312 address cases** and **256 receive transitions**, while the chroma test retained one input group per clock. Use the source overlays together in the joined camera and worst-mixer replay before fitting. [Bank A and HIP test](p1-q116-f49-bank-address-rx-valid-directed.json) · [Chroma test](p1-q116-chroma-fdct-capture-directed.json) · [Named Bank A and raw HIP audit](audit_q116_bank_rx_boundaries.tcl)

### Packed transform timing diagnosis

The routed `a43436fe` Fitter report maps 96 forward and 96 inverse multiply-add lanes. The forward audit observed 224 of its 256 required arcs. All 32 missing checks are between the packed operand and sum registers. In tile 1 luma lane 24, an archived path reaches `operand_b[1]` at `add_120~DATAOUTA0|ay[1]`, and another launches from `result_sum[23]` through `|resulta[23]` on that same DSP site. Tile 0 chroma also has a packed input whose logical register comes from a neighboring lane. The inverse audit stopped after four upstream checks. [Archived endpoint witnesses](p1-q116-level41-high-packed-dsp-witness.json)

The focused probe uses those three observed lanes. It checks the archived ingress and available egress controls and one internal operand-to-sum pair per lane with setup and hold timing. The inverse case uses operand and result bit 16 from the archived ingress and fitted register list. It records unrestricted paths from that inverse result and incoming paths to observable sums as diagnostics. TimeQuest expands lookups to include duplicate relatives, so each directed query passes the exact node objects selected during enumeration. `nodes.tsv` records additional operand names from the lookup. The portable fixture covers duplicate expansion, an absent exact register and missing internal arcs. The guarded run on the routed database reproduced all five archived controls with positive slack. The six logical operand-to-sum queries and six unrestricted incoming queries to those exact sums yielded no paths. Each selected DSP exposed `~reg0` and `~reg1`. The detailed reports identify `~reg0` as a physical ingress endpoint reached through AY pins with `clk[0]`. The primitive register pair still requires a directed query. [Exact-node routed receipt](p1-q116-level41-high-packed-dsp-witness.json) [TimeQuest report controls](https://docs.altera.com/r/docs/683641/25.3.1/quartus-prime-pro-edition-user-guide/report-timing)

On the fitted `f49cd40b` database, the primitive diagnostic bound both selected names to one physical tile 1 DSP and enumerated **67 enabled synchronous edges**. It stopped at an ingress endpoint mismatch before the internal setup and hold queries. That run leaves the internal arc unresolved. The updated probe records mismatched endpoints and continues the independent queries for each lane. [Exact f49 partial diagnostic](p1-q116-f49-packed-dsp-probe-result.json)

```sh
python3 "$stripe/prepare_p1_dsp_endpoint_probe.py" "$LEVEL41_Q116" "$DSP_FOCUS"
tclsh "$stripe/test_probe_p1_dsp_endpoints.tcl" "$DSP_FOCUS/focus.tsv"
cd "$LEVEL41_Q116/paired/fit-project"
quartus_sta -t "$stripe/probe_p1_dsp_endpoints.tcl" hawkeye_prores_av1_fit "$DSP_FOCUS/focus.tsv" "$DSP_FOCUS/reports"
```

The primitive follow-up checks the exact `~reg0` and `~reg1` setup and hold pair and confirms both registers are buried in the same fitted DSP. Its external paths require matching DSP data and clock pins on that physical site. It records enabled and disabled data edges in the cell timing graph and checks for a directed path within that cell. Intermediate registers stop the traversal. The graph and false-path reports explain what TimeQuest exposes. They provide separate evidence from the required setup and hold results. The probe uses the fitted project's constraints. The four-corner audit governs signoff. [Timing Netlist edge API](https://docs.altera.com/r/docs/683432/26.1/quartus-prime-pro-edition-user-guide/get_edge_info-quartus-sta) [Timing exception reporting](https://resources.altera.com/quartushelp/26.1/tafs/tafs/tcl_pkg_sta_ver_1.0_cmd_report_exceptions.htm)

The preparation defaults to the three archived lanes, accepts repeated `--select` labels and supports `--all` to compare the 192 macros in a checked final fit inventory. Reports include a detailed trace for each path when selecting up to four lanes. The wider census writes edge, path and cell tables. The probe uses the slow 100 °C corner and requires a guarded TimeQuest slot.

```sh
python3 "$stripe/prepare_p1_dsp_primitive_probe.py" "$LEVEL41_Q116/paired/fit-project" \
  "$LEVEL41_Q116/dsp-inventory/inventory.json" "$DSP_PRIMITIVES" \
  --witness "$stripe/p1-q116-level41-high-packed-dsp-witness.json"
tclsh "$stripe/test_probe_p1_dsp_primitive_arcs.tcl" "$DSP_PRIMITIVES/primitive-cases.tsv"
cd "$LEVEL41_Q116/paired/fit-project"
quartus_sta -t "$stripe/probe_p1_dsp_primitive_arcs.tcl" hawkeye_prores_av1_fit \
  "$DSP_PRIMITIVES/primitive-cases.tsv" "$DSP_PRIMITIVES/reports"
```

For an existing standalone stripe capture, `score_captured_stripe.py` streams both decoder checks and scores the fenced packets directly against the NV12 reference. It records per-frame VMAF, luma and chroma PSNR and SSIM without writing full-size raw decodes. Its fifth percentile uses nearest rank, matching the branch's board quality scorer. The earlier standalone one- and 16-picture receipts use linear interpolation.

Production qualification requires a rate control profile that fits the tile and packet limits, meets the real-time deadlines and achieves mean VMAF ≥90 and p05 ≥85 for at least ten seconds of each held-out content class. A candidate quantizer selection policy needs to predict tile demand before encoding and reserve margin for packet syntax. A whole-frame retry would add roughly 32 ms of stripe service before retirement, exceeding the remaining latency margin in the progressive camera model. Measure the packet budget and quality across every frame of each clip.

The detailed reference consists of the first 300 pictures from the Agilex 5 UHD mixer capture. A replay from its original AVC source through the checked box scaler reproduced all 933,120,000 NV12 bytes. The scoring time base is 30000/1001 for both the RTL and software outputs. [Source and scaler provenance](held-out-300-source.json)

The same-rate q120 comparison used all-intra libaom with two tiles on the same 300 reference pictures. The stock decoders agreed. Software measured **96.553 mean VMAF / 96.296 p05** at **17.133 Mb/s**, within **0.071%** of the measured 17.121 Mb/s q120 RTL rate. The runner keeps the encoded candidate and streams both stock decoders into the quality scorer without writing raw reconstructions. Run it on the matching RTL receipt and verified scaler reference. [Software result](held-out-q120-300-software-result.json)

```sh
python3 "$stripe/score_software_av1_reference.py" "$HELD_OUT_NV12" "$RTL_QUALITY_RECEIPT" \
  "$SOFTWARE_RESULT" --ffmpeg "$FFMPEG"
```

The rate-matched libaom comparison for the complete q118 mixer run delivered 19.008 Mb/s, within 0.213% of the 18.968 Mb/s RTL result. It measured **96.808 mean and 96.715 p05 VMAF** over the same 300 pictures, and both independent decoders matched. [Software q118-rate comparison](held-out-q118-300-software-result.json)

## Eight-tap mixer luma scaling

The software prototype applies separable symmetric Q8 taps `[-2, -11, 30, 111, 111, 30, -11, -2]` at the half-pixel centers in both axes. It clamps source indices to the image extent and rounds and saturates to eight bits after each pass. The original UHD decoder output reproduced every sample of the pinned FPGA box raster before the program replaced its luma. The resulting chroma is byte identical to the FPGA box output.

Against independent limited-range BT.470 BG Lanczos scaling of the same 300 pictures, mean VMAF increased from **94.425 to 94.878** and p05 increased from **93.202 to 94.657**. The filter improved 137 pictures and reduced VMAF on 163 pictures, with per-picture changes from −0.686 to +1.920. [Scaler receipt](mixer-luma-q8-result.json)

On the first four pictures, the same q116 RTL encoder and memory jitter produced **88.409 mean VMAF** from the box input and **90.002** from the filtered input. Every decoded picture improved. The stream went from 336,101 to 334,741 bytes, and worst stripe release went from 3,894,741 to 3,883,330 cycles at the same modeled clock. Both stock decoders matched for each output. The four-picture sample leaves the full-sequence end-to-end score open. [Four-picture comparison](mixer-luma-q8-result.json)

The 300-picture comparison reuses the compiled `a43436fe` q116 Level 4.1 High encoder from the hard mixer replay at the same modeled DDR latency and jitter. Its filtered input contains 933,120,000 bytes and matches all three sealed Q8 hashes, with exact box chroma in every frame. The scorer checks the known four-picture coded prefix, verifies both stock decodes on the complete capture and pipes the independent limited-range BT.470 BG Lanczos reference directly to libvmaf. It checks the first four pictures of each stream against the canonical planar I420 scorer and requires identical per-frame VMAF, PSNR and SSIM. The existing 300-picture box capture provides **88.709 mean VMAF and 88.178 p05** for comparison. [Q8 scaler evidence](mixer-luma-q8-result.json) [Box encoder quality](p1-q116-mixer-end-to-end-quality.json)

All 300 filtered pictures completed with **89.449 mean VMAF and 88.838 p05**, gains of **0.740** and **0.659** over the box capture. The fifth percentile clears 85. The mean remains **0.551** below the limit of 90. Both stock decoders produced identical I420. The stream averaged **19.886 Mb/s** and worst modeled encoder service was **3,875,498 cycles**, equivalent to **32.254 fps** at 125 MHz. The result uses software-generated Q8 reference surfaces at the encoder RTL boundary. [Full 300-picture Q8 receipt](mixer-luma-q8-full300-result.json)

```sh
set -o pipefail
nice -n 17 "$FFMPEG" -nostdin -hide_banner -v error -xerror -threads 1 -i "$MIXER_SOURCE" \
  -map 0:v:0 -frames:v 300 -f rawvideo -pix_fmt yuv420p -threads 1 pipe:1 |
  nice -n 17 "$SCALE_LUMA_Q8" "$MIXER_NV12" 300 > "$Q8_NV12.part"
read -r seal _ < <(sha256sum "$Q8_NV12.part")
test "$seal" = bdf235bcdc513e9a78b7134b494dafa45785be590e789d8a27952d95df57c924
mv -- "$Q8_NV12.part" "$Q8_NV12"
nice -n 17 python3 "$stripe/replay_q116_filtered_mixer.py" "$LEVEL41_Q116" "$MIXER_SOURCE" \
  "$MIXER_NV12" "$Q116_MIXER_AV1" "$Q8_NV12" "$Q8_MIXER_REPLAY" "$FFMPEG"
```

An eight-UHD-pixel beat can feed four output lanes. Use adjacent beats for the horizontal edge samples. Pair symmetric taps before the constant arithmetic and register the rounding boundary so the horizontal result stays eight bits. Each pass needs a signed 18-bit accumulator. Eight 1,920-byte row banks hold 15 KiB and can each use a 480×32 organization before any additional padding or FIFO storage. The first resource estimate is eight M20Ks for the luma rows. The shifts and adds can implement the fixed weights in fabric. Preserve the box chroma path and recheck routing, edge handling, bandwidth and packet timing after building the scaler RTL. [Arria 10 embedded memory configurations](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook)

Run the pipeline from a scratch directory to retain the VMAF log without saving raw video. Set `stripe`, `FFMPEG`, `MIXER_SOURCE`, and `MIXER_NV12` to absolute paths. The NV12 input is the verified box raster from the first 300 source pictures.

```sh
cc -std=c11 -O3 -Wall -Wextra -Werror "$stripe/scale_luma_q8.c" -o scale_luma_q8
set -o pipefail
align='format=yuv420p,settb=1001/30000,setpts=N'
scale='scale=1920:1080:flags=lanczos+accurate_rnd:in_range=tv:out_range=tv:in_color_matrix=bt470bg:out_color_matrix=bt470bg'
"$FFMPEG" -nostdin -v error -xerror -threads 1 -i "$MIXER_SOURCE" -map 0:v:0 \
  -frames:v 300 -pix_fmt yuv420p -threads 1 -f rawvideo pipe:1 |
  ./scale_luma_q8 "$MIXER_NV12" 300 |
  "$FFMPEG" -nostdin -v error -xerror -filter_complex_threads 1 -threads 1 \
    -f rawvideo -video_size 1920x1080 -pixel_format nv12 -framerate 30000/1001 -i pipe:0 \
    -threads 1 -i "$MIXER_SOURCE" \
    -filter_complex "[0:v]$align[filtered];[1:v]trim=end_frame=300,$scale,format=yuv420p,$align[source];[filtered][source]libvmaf=log_fmt=json:log_path=scaler-vmaf.json:model=version=vmaf_v0.6.1:n_threads=1:shortest=1:repeatlast=0" \
    -frames:v 300 -enc_time_base filter -fps_mode passthrough -f null -
```

The isolated streaming RTL implements one separable pass. Five elastic stages capture the symmetric sums, constant products, positive and negative partial sums, signed subtraction, and saturation. A directed replay checked 16,632 outputs over four and eight lanes, including 1,152 outputs from the two clamped raster passes. It covered signed saturation, held output, blocked input, and reset with all stages occupied. [RTL receipt](mixer-luma-q8-rtl-result.json)

```sh
"$VERILATOR" --binary --timing --assert -j 1 --timescale-override 1ns/1ps \
  --top-module scale_luma_q8_lanes_tb --Mdir "$SCALER_RTL_OBJ" \
  "$stripe/scale_luma_q8_lanes.sv" "$stripe/scale_luma_q8_lanes_tb.sv"
"$SCALER_RTL_OBJ/Vscale_luma_q8_lanes_tb"
```

The isolated raster module keeps three preceding and three lookahead source samples around each eight-pixel input beat. It replicates the first and last samples when a horizontal tap crosses the current row. The horizontal pipeline writes four-pixel words to the row ring. Output row `y` consumes horizontal rows `2*y-3` through `2*y+4`, using registered bank reads and bypassing the arriving word for the latest tap. Top and bottom taps reuse the first or last retained row. After the last input row, the scheduler drains both bottom output rows and resumes at the next frame. A directed C differential checks consecutive complete rasters, both lane widths, held input and output beats, frame-end markers, and reset with backpressure. [Raster receipt](mixer-luma-q8-raster-result.json)

```sh
python3 "$stripe/test_scale_luma_q8_raster.py" "$SCALER_RASTER_SMALL" --verilator "$VERILATOR"
python3 "$stripe/test_scale_luma_q8_raster.py" "$SCALER_RASTER_MINIMUM" \
  --width 16 --height 4 --verilator "$VERILATOR"
python3 "$stripe/test_scale_luma_q8_raster.py" "$SCALER_RASTER_FULL_WIDTH" \
  --width 3840 --height 24 --verilator "$VERILATOR"
```

Integration requires the active decoder's luma stream, the existing box chroma path and a packed output FIFO that keeps luma ahead of chroma through stalls. Check the combined backpressure path and row-bank routing at the production clock after integrating those interfaces.

### ProRes normalized column transpose

The UHD parser advances slices in macroblock raster order. The four-worker decoder retires each original slice through its last Cr column before selecting the next slice. For luma, each 16×16 macroblock emits eight-pixel columns from the two top blocks left to right, followed by the two bottom blocks left to right. `prores_nv12` preserves the luma coordinates and supplies eight normalized Y bytes per column. The first unchanged Blackmagic LT picture exercised all four workers under memory and output stalls. All 1,036,800 accepted luma column coordinates followed that order, and all 8,294,400 normalized Y bytes matched the stock FFmpeg decode. The sequence opens one incomplete 16-row group at a time. [Original decoder and adapter receipt](prores-luma-column-raster-result.json)

`prores_luma_column_raster.sv` tracks the next x coordinate independently for each eight-row half. Two slots let one group fill while the other drains. Eight inferred 64-bit banks select columns by x modulo eight. Each bank reads one column in parallel, and the registered row index selects the eight bytes in raster order. The eight-byte output maps to `scale_luma_q8_raster` with `LANES=4`. The first group requires 7,680 accepted columns before its first registered raster read. Two complete groups hold 120 KiB of valid data. Concatenating slot, half and column addresses uses 128 KiB of declared storage including padding. The standalone test covered a full 3840×2160 picture and two more row groups, 8,417,280 exact raster bytes, simultaneous read and write, held words, reset with both slots full, and malformed coordinates.

When joining the scaler, send chroma to the existing box path and keep the scaler's vertical row ring active across all 16-row boundaries. Include decoder status, drained luma and chroma, and final DDR write completion in the picture fence. The port audit and the transpose use isolated RTL simulations. Measure fitted RAM use, timing and end-to-end scaler performance on the joined candidate.

```sh
python3 "$stripe/test_prores_luma_column_raster.py" "$COLUMN_RASTER_TEST" --verilator "$VERILATOR" \
  --native-project "$Q116_PAIRED_MODEL_PROJECT" --clip "$BLACKMAGIC_LT_MOV" --ffmpeg "$FFMPEG"
```

The joined standalone replay sends the first original Blackmagic packet through the four-worker ProRes decoder, NV12 normalization, transpose and Q8 filter. It compares all 8,294,400 input raster luma bytes and 2,073,600 filtered 1080p luma bytes with stock FFmpeg and the fixed-point C oracle. The 1,036,800 chroma bytes match the box control. Both schedules preserve the frame markers, complete 236,885 compressed-memory reads and hold outputs stable through backpressure. Both transpose slots fill, its output register holds one word, and all five stages of both filters fill. [Joined replay receipt](prores-q8-luma-frame-result.json)

| Shared output-word service | Box clocks to picture fence | Q8 clocks to picture fence | Q8 first-luma delay |
| --- | ---: | ---: | ---: |
| Always ready | 2,084,863 | 2,093,519 | 17,097 clocks |
| Periodic input and output stalls | 3,341,768 | 2,713,660 | 21,534 clocks |

The test grants one output word per cycle and alternates between waiting Q8 luma and box chroma. Separate outputs let the filter and chroma path keep working through more of the imposed stalls. The figures measure the standalone decoder and scaler through the picture fence. The production DDR write queues, encoder and PCIe transaction timing require a joined run.

```sh
python3 "$stripe/test_prores_q8_luma_frame.py" "$Q8_FRAME_TEST" "$Q116_PAIRED_MODEL_PROJECT" \
  "$BLACKMAGIC_LT_MOV" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

### Bank 2B surface output

The Q8 output transpose collects four 1920-pixel rows in each of two slots. Four banks store packed raster words by row. A read selects the same x in every row and emits the existing writer's four vertical bytes, `write_offset = y * 1920 + x` and `write_row = y % 8`, with `y` advancing in groups of four. The two slots hold 15 KiB of pixels in 16 KiB of declared storage. Box chroma retains its two-byte addressed column format. The arbiter holds its selected column through stalls. The writer receives decode completion after the final luma column and pending chroma have been accepted.

The standalone joined replay uses the exact paired Bank 2B writer and stripe-fence RTL. It checks 518,400 luma column tags, 97,200 unique aligned writes and B responses, and every byte of the 3,110,400-byte independent NV12 reference. The 17 fences rise in raster order as their luma and chroma writes are acknowledged. The last fence covers 56 luma and 28 chroma rows. The ready run took 2,095,583 model clocks. Independent AW, W and B stalls increased that to 2,969,386 clocks and exercised both transpose slots, both writer ingress registers, all four completed-line slots, and all eight B credits. The final-B-error replay returned `0xf2`, cleared visible fence bits and withheld the surface. [Surface writer replay receipt](prores-q8-bank2b-result.json)

```sh
python3 "$stripe/test_prores_q8_bank2b.py" "$Q8_BANK2B_TEST" "$Q116_PAIRED_MODEL_PROJECT" \
  "$Q8_FRAME_TEST" --verilator "$VERILATOR"
```

### Opt-in q116 board model

`stage_q116_eight_tap.py` takes the exact paired q116 timing control and creates a separate deck. Both model and fit manifests bind the experimental decoder and its filter modules under the existing decoder compile unit. The production packet reader, surface writer, fences and AV1 encoder retain their interfaces. The decoder presents successful completion after the final luma and chroma columns leave the registered writer handoff. On a compressed-read error it discards provisional filter data, accepts any remaining decoder columns, and holds a previously offered writer column until accepted. The experimental four-worker join observes the workers' latched status while their output drains.

The board harness elaborated in Verilator. An early failed compressed read returned status `9` with zero writer columns. A mid-picture failure returned status `31`, held its already offered column stable for 59 abort clocks, and drained all 46,388 issued writes. The writer cleared the fence mask and withheld the failed surface. Both clean retries reproduced all 97,200 NV12 lines without a global reset. [Staged decoder and cancellation receipt](p1-q116-eight-tap-deck-result.json)

```sh
python3 "$stripe/stage_q116_eight_tap.py" "$Q116_NARROW_PAIRED" "$Q116_EIGHT_TAP_PAIRED" \
  --lint --cancel-test "$Q8_FRAME_TEST" --verilator "$VERILATOR"
python3 "$stripe/capture_q116_eight_tap_first_frame.py" "$Q116_EIGHT_TAP_PAIRED" "$Q8_FRAME_TEST" \
  "$Q116_PACKET_MODEL" "$Q116_MIXER_RECEIPT" "$Q116_EIGHT_TAP_ORACLE" --ffmpeg "$FFMPEG"
```

The matched oracle uses original Blackmagic compressed packet 0 at PTS and DTS zero with duration 1001 in time base 1/30000. The sealed q116 encoder uses the independent filtered NV12 with Q8 Y and box UV, the 23-frequency luma window and 10-frequency chroma window. It produced one 63,752-byte keyframe in 3,229,298 encoder-only model cycles. Both stock decoders matched. [One-picture AV1 oracle](p1-q116-eight-tap-first-frame-oracle.json)

The native board model ran one descriptor with the original packet and a 128 KiB output slot. It checked all 3,110,400 independent NV12 bytes at the Bank 2B writer, acknowledged all 17 stripe fences in order and captured the exact 63,752-byte AV1 access unit through C2H. Both stock decoders matched. Modeled release to host took 32.904 ms against a 50 ms deadline. H2C took 5.075 ms, decode start to codec completion took 27.003 ms, and codec completion to host took 0.824 ms. The first and last stripe fences followed release by 6.265 and 23.474 ms. This is a one-picture functional and latency check with modeled PCIe and DDR. [Joined board-model receipt](p1-q116-eight-tap-first-frame-board-result.json)

```sh
python3 "$stripe/replay_q116_eight_tap_first_frame.py" "$Q116_EIGHT_TAP_PAIRED" \
  "$Q8_FRAME_TEST/private-first.icpf" "$Q116_EIGHT_TAP_ORACLE" "$Q116_EIGHT_TAP_BOARD_TEST" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

The paced six-picture board model passes all 102 stripe fences and checks 18,662,400 written NV12 bytes against independently generated Q8 Y plus box UV. The 384,855 captured AV1 bytes match their six packet oracles, and both stock decoders agree. At 32 Hz offered cadence the modeled host delivered 31.911 fps. Worst release-to-host latency was 33.362 ms, the longest completion interval was 31.472 ms, and no picture exceeded 50 ms. [Six-picture board and quality receipt](p1-q116-eight-tap-six-result.json)

| q116 scaler | Mean VMAF | p05 VMAF | AV1 Mb/s | Modeled delivered fps |
| --- | ---: | ---: | ---: | ---: |
| Box | 90.407 | 89.346 | 15.238 | 31.898 |
| Eight-tap luma with box chroma | 91.331 | 90.230 | 15.379 | 31.911 |

Both VMAF scores use the same six-picture independent Lanczos reference and q116 encoder settings. The Q8 result gains 0.924 mean and 0.884 p05 VMAF, with 0.92% more AV1 bytes. The clip prefix spans 0.2002 seconds. The longer held-out quality and physical throughput gates remain separate.

```sh
python3 "$stripe/replay_q116_eight_tap_six.py" "$Q116_EIGHT_TAP_PAIRED" "$BLACKMAGIC_LT_MOV" \
  "$Q116_PACKET_MODEL" "$Q116_MIXER_RECEIPT" "$Q116_BOX_SIX_RUN" "$Q116_EIGHT_TAP_SIX_RUN" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

### Eight-tap luma with the retimed writer

The `97fea322` pair places the Q8 front end on the sealed `e0494d26` control. The combined decoder and retimed row-slot writer reproduce the four original cancellation and retry tests cycle for cycle. The clean retries each acknowledge **97,200** lines. The mid-picture error holds the offered column for **59** clocks, drains **46,388** writes and permits a clean retry. The exact `e0494d26` encoder oracle produces a **63,752-byte** Level 4.1 High access unit. Its coded frame body matches the earlier Q8 oracle and both stock decoders reconstruct identical pixels. [Combined cancellation proof](p1-q116-local-fences-eight-tap-cancel.json) · [Matched Level 4.1 High oracle](p1-q116-local-fences-eight-tap-first-frame-oracle.json)

The joined one-picture model submits the untouched ProRes packet and verifies all **3,110,400** Q8 Y and box UV bytes through the new writer, all **17** stripe fences and the exact AV1 capture from C2H. Both stock decoders agree. Release to host is **32.966 modeled ms**. Paced performance, routed timing and hardware remain separate checks. [Joined one-picture receipt](p1-q116-local-fences-eight-tap-first-frame-board-result.json)

```sh
python3 "$stripe/stage_q116_eight_tap.py" "$LOCAL_FENCES_Q116/paired" "$Q8_LOCAL_FENCES/paired" \
  --lint --cancel-test "$Q8_FRAME_TEST" --verilator "$VERILATOR"
python3 "$stripe/capture_q116_eight_tap_first_frame.py" "$Q8_LOCAL_FENCES/paired" "$Q8_FRAME_TEST" \
  "$LOCAL_FENCES_Q116/mixer-four/av1_camera_bank_a_packet_tb-obj/Vav1_camera_bank_a_packet_tb" \
  "$LOCAL_FENCES_Q116/mixer-four/result.json" "$Q8_LOCAL_FENCES/first-oracle" --ffmpeg "$FFMPEG"
python3 "$stripe/replay_q116_eight_tap_first_frame.py" "$Q8_LOCAL_FENCES/paired" \
  "$Q8_FRAME_TEST/private-first.icpf" "$Q8_LOCAL_FENCES/first-oracle" "$Q8_LOCAL_FENCES/first-board" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```
