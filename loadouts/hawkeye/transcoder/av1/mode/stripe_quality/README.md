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

For an existing standalone stripe capture, `score_captured_stripe.py` streams both decoder checks and scores the fenced packets directly against the NV12 reference. It records per-frame VMAF, luma and chroma PSNR and SSIM without writing full-size raw decodes. Its fifth percentile uses nearest rank, matching the branch's board quality scorer. The earlier standalone one- and 16-picture receipts use linear interpolation.

Production qualification requires a rate control profile that fits the tile and packet limits, meets the real-time deadlines and achieves mean VMAF ≥90 and p05 ≥85 for at least ten seconds of each held-out content class. A candidate quantizer selection policy needs to predict tile demand before encoding and reserve margin for packet syntax. A whole-frame retry would add roughly 32 ms of stripe service before retirement, exceeding the remaining latency margin in the progressive camera model. Measure the packet budget and quality across every frame of each clip.

The detailed reference consists of the first 300 pictures from the Agilex 5 UHD mixer capture. A replay from its original AVC source through the checked box scaler reproduced all 933,120,000 NV12 bytes. The scoring time base is 30000/1001 for both the RTL and software outputs. [Source and scaler provenance](held-out-300-source.json)

The same-rate q120 comparison used all-intra libaom with two tiles on the same 300 reference pictures. The stock decoders agreed. Software measured **96.553 mean VMAF / 96.296 p05** at **17.133 Mb/s**, within **0.071%** of the measured 17.121 Mb/s q120 RTL rate. The runner keeps the encoded candidate and streams both stock decoders into the quality scorer without writing raw reconstructions. Run it on the matching RTL receipt and verified scaler reference. [Software result](held-out-q120-300-software-result.json)

```sh
python3 "$stripe/score_software_av1_reference.py" "$HELD_OUT_NV12" "$RTL_QUALITY_RECEIPT" \
  "$SOFTWARE_RESULT" --ffmpeg "$FFMPEG"
```

The rate-matched libaom comparison for the complete q118 mixer run delivered 19.008 Mb/s, within 0.213% of the 18.968 Mb/s RTL result. It measured **96.808 mean and 96.715 p05 VMAF** over the same 300 pictures, and both independent decoders matched. [Software q118-rate comparison](held-out-q118-300-software-result.json)
