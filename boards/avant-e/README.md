# Avant-E FT601 HEVC to AV1

This loadout targets LAV-AT-E70-3LFG1156C on the Avant-E evaluation board with a UMFT601X-B in FMC2/J54. It reuses Transcodium's Agilex 5 HEVC Main decoder, 2×2 planar box filter and fixed-qindex-60 AV1 Main encoder. The initial image receives one supported 3840×2160 progressive 8-bit 4:2:0 HEVC IDR access unit at a time and returns one 1920×1080 AV1 key picture. Each request starts a fresh sequence. The demo uses five synthetic IDRs from the Agilex 5 fixture. The initial image uses a single 66.67 MHz FT601 clock and on-chip storage. The separate `gop` image uses a 100 MHz codec and AXI domain with LPDDR4 reference surfaces.

The nine-route demo and qualification sequence is in the [Avant-E hardware demo plan](../../docs/avant-e-hardware-demo-plan.md).

## Verification

The five-picture simulation reproduced all 11,254 AV1 bytes from the reference. Both dav1d and libaom matched the archived reconstruction hashes for all five pictures. The existing Agilex 5 regression also matched all 33,602 AV1 bytes and fifteen reconstructed pictures after the shared scaler change. The pin-level simulation matched four echo patterns with FIFO stalls.

Radiant 2026.1 routed both images at 66.67 MHz. The corrected codec image used 6,506 LUTs, 1,858 registers, 24 EBRs and five DSP blocks. The router estimated +1.044 ns setup and +0.083 ns hold slack. The routed timing report has zero violations at the reported corners. The asynchronous board reset is listed separately among unconstrained endpoints.

The bench verified five live echo transactions, five byte-exact hardware transcodes, and ten byte-exact repeats with the pictures reordered. The hardware produced 11,254 AV1 bytes in the five-picture run, and both independent decoders matched every reference frame hash. USB request-to-response time for that run was 26.4–31.1 ms per picture. The FT601 link negotiated at USB High Speed (480 Mb/s) on a host port with no SuperSpeed companion. Both images were loaded into SRAM.

The IDR image sustained 29.99939 FPS in the paced 600-picture run. All 1,350,480 AV1 bytes matched, zero deadlines were missed, and request-to-response latency was 27.045 ms median, 32.015 ms p99 and 32.109 ms maximum. A 120-picture unpaced check sustained 35.87068 FPS. A separate 18,000-picture paced run sustained 30.00003 FPS, matched all 40,514,400 AV1 bytes, and missed zero deadlines. Median, p99 and maximum round-trip latency were 26.882, 32.015 and 32.676 ms. All three runs used the 480 Mb/s link.

The GOP AXI simulation matched all 33,602 AV1 bytes across 15 pictures with both decoder oracles. It also rejected an orphan P and restarted an interrupted GOP at an IDR under AXI backpressure. The original SCU200 Boat IDR is 180,098 bytes and uses a different PPS. A direct codec simulation consumed all of it and returned parameter-profile status `0x20` with zero decoded pixels. The USB command also limits one access unit to 65,535 bytes.

The GOP image trained LPDDR4 on the Avant-E, rejected an orphan P request, recovered at an IDR after a deliberately interrupted GOP, and returned all 15 reference pictures. The 33,602-byte hardware capture matched the Agilex 5 output byte for byte, and both AV1 decoders matched all frame hashes. Radiant routed the 100 MHz image with zero reported corner violations over 99.7651% timing coverage. The router estimated +0.474 ns setup and +0.005 ns hold slack.

| GOP replay over the 480 Mb/s link | Pictures | Steady FPS | Missed deadlines | p99 round-trip |
| --- | ---: | ---: | ---: | ---: |
| Paced at 30 FPS | 600 | 29.93959 | 542 | 38.312 ms |
| Unpaced | 120 | 30.50706 | — | 38.050 ms |
| Paced at 25 FPS | 600 | 25.00079 | 0 | 38.357 ms |

Every returned packet matched. At 30 FPS all 400 P pictures and 142 IDRs missed their deadlines. Median round trip was 37.028 ms for P pictures and 24.788 ms for IDRs. A separate preflight of three input reductions derived from Boat cleared the header check after normalizing chroma-location metadata, then each was rejected with codec status `0x5b` and zero decoded pixels. The natural-color endurance run remains open.

## Build and program

Use Radiant 2026.1 with Synplify and the extracted Avant-E FMC reference export, `avant-e-fmc-camera-ddr-reference-20261107.tar.gz`. The build reads the previously exercised FT601 bridge RTL from that export. The pinout and FIFO timing constraints come from the same reference. Verify FMC2 and the 1.8 V FMC2 rails using its `docs/FMC-AND-DDR.md`. The bridge uses 245 FIFO mode, one channel, and a 66.67 MHz FIFO clock.

From the Transcodium root, with `REFERENCE` set to the absolute path of the extracted reference directory and Radiant on PATH:

```sh
radiantc boards/avant-e/build.tcl /absolute/build-echo "$REFERENCE" echo
radiantc boards/avant-e/build.tcl /absolute/build-codec "$REFERENCE" codec
radiantc boards/avant-e/build.tcl /absolute/build-gop "$REFERENCE" gop
```

The echo profile has the board interface and command parser. The codec profile supports echo and HEVC. Review the routed timing report before loading an image. Use the reference's SRAM programmer on the idle, identified Avant-E. Confirm that the connection exposes the intended JTAG cable and that the detected IDCODE matches `0x790A4043`.

```sh
python3 "$REFERENCE/tools/program_sram.py" \
  --bit /absolute/build-echo/impl/avant_transcodium_impl.bit \
  --output /absolute/program-echo --execute
```

The host adapter comes from the reference export and uses the PyD3XX 1.2.0 Linux binding. With permission to access the FT601 and with `PYTHONPATH` pointing to the reference's `host/` directory:

```sh
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/demo.py probe
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/demo.py echo
```

Load the codec image with the same SRAM programmer, then run the FPGA demo and independently verify its output:

```sh
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/demo.py run avant-e.obu
python3 boards/avant-e/demo.py verify avant-e.obu
```

The hardware runner compares each returned access unit with the board reference and reports USB request-to-response time. The verifier checks bytes and the reconstructed frame hashes independently with dav1d and libaom. Check negotiated USB speed with `lsusb -t` before reporting SuperSpeed results.

The cadence runner records every completion, checks every output and reports deadline misses and latency percentiles:

```sh
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/cadence.py idr-600.csv --count 600
```

After loading the GOP image, run the memory readiness probe, interrupted-GOP check and fixture capture together:

```sh
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/demo.py gop avant-gop.obu
python3 boards/avant-e/demo.py verify-gop avant-gop.obu
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/cadence.py gop-600.csv --count 600 --gop
```

## Profile DDR writes

The GOP image selects one or four 32-byte AXI write beats per burst at runtime. One beat is the reset default. The four-beat path clips bursts at a 4 KiB boundary or the end of the surface. A burst already issued to AXI retains its address, payload, and length until it drains through the controller.

```sh
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/cadence.py gop-1beat.csv --gop --write-beats 1
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/cadence.py gop-4beat.csv --gop --write-beats 4
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/cadence.py gop-4beat-18000.csv --gop --write-beats 4 --count 18000
```

The runner checks every output and the number of physical AXI write requests. Each run also sends 30 packets with the same USB lengths through the orphan-P rejection path to measure transfer overhead with codec work suppressed. The CSV reports D3XX write and read call durations. The read call in the normal run includes time waiting for the FPGA. The device reports 100 MHz cycle counts from the first accepted input byte to codec completion, including exposed reference and write wait cycles and final AXI drain cycles. Reference wait counts when the scaler and write path can accept the beat. Write wait counts when the scaler and reference path can accept it.

The instrumented SRAM image routed at 100 MHz with zero reported setup or hold violations over 99.7817% timing coverage. The router estimated +0.237 ns setup and +0.016 ns hold slack. Both modes ran over the same USB High Speed link at 480 Mb/s. The preserved GOP image passed a separate 120-picture, 25 fps control with zero missed deadlines.

| AXI write beats per burst at 30 fps | Pictures | Missed deadlines | Median round trip | p99 round trip |
| --- | ---: | ---: | ---: | ---: |
| 1 | 600 | 532 | 36.417 ms | 38.337 ms |
| 4 | 600 | 0 | 25.337 ms | 27.213 ms |
| 4 | 18,000 | 0 | 25.493 ms | 27.242 ms |

Every output matched the 15-picture synthetic IDR/P/P reference, totaling 1,344,080 AV1 bytes in each 600-picture run. AXI write requests per picture fell from 388,800 to 97,200. Median P-picture device time fell from 35.808 ms to 24.636 ms. Median exposed write wait fell from 12.931 ms to zero and median exposed reference wait rose from 0.494 ms to 8.161 ms. In the codec-suppressed control, the 20 P-sized USB transfers in each mode took at most 0.921 ms and 0.367 ms respectively.

The 18,000-picture run sustained 29.99998 fps and matched all 40,322,400 AV1 bytes. Maximum round-trip latency was 27.844 ms. A separate four-beat hardware capture matched the complete 33,602-byte fixture, and both dav1d and libaom matched all 15 decoded frame hashes.

To rerun both write modes in the AXI simulation below, run the same binary with `AVANT_WRITE_BEATS=1` or `AVANT_WRITE_BEATS=4` and use a separate output file for each invocation.

## Natural-color Boat replay

The separate `natural` profile uses the SCU200 natural-color Main IDR and skip-P decoder, pitched LPDDR4 reference surfaces, and the spatial AV1 encoder. The Boat fixture uses the original 180,098-byte SCU200 IDR followed by two generated skip-P packets that reuse its decoded texture. The original footage is Netflix El Fuente under CC BY 4.0. [SCU200 fixture provenance](../../benchmarks/scu200/README.md)

The RTL replay with on-demand CABAC context initialization and AXI backpressure matched all 37,324,800 UHD NV12 bytes from stock HEVC decode and all 16,384 AV1 bytes from the independent spatial encoder model. The IDR took 10,347,328 simulated clocks. The two skip-P pictures took 4,444,188 and 4,444,217 clocks. Dav1d and libaom matched all three output frame hashes.

The first physical test passed routed setup and hold at 100 MHz and trained LPDDR4. The 180,098-byte FT601 transport control completed with the expected rejection response in about 5.7 ms. The original Boat IDR and two smaller SCU200 IDRs timed out when sent through the codec. The timing-closed 50 MHz image rejected Boat and timed out on the smaller IDR even with paced 512-byte USB writes. With the instrumented image, eight consecutive Boat requests each captured and replayed all 180,098 bytes, wrote 220 provisional surface words, received 45 AXI write responses and returned status `0xe7` before issuing an AXI read. The restored four-beat synthetic control passed 120 pictures at 30 fps with zero misses.

The build defaults to 50 MHz for `natural`. The on-demand CABAC build at that clock routed with zero setup and hold violations and 99.9508% timing coverage. The FT601 FIFO and LPDDR4 keep their reference clock settings.

The 50 MHz on-demand image trained LPDDR4 and captured the original 180,098-byte Boat IDR with the expected input CRC of 589. Two diagnostic replays stalled after 204 and 214 bytes, with the replay byte pending and the decoder holding ready low. Both replay CRCs matched the corresponding input prefixes. The smaller 22,891-byte SCU200 IDR also stalled, after 144 bytes with a matching replay CRC. The hardware returned `0xe1` at about 1.34 seconds and produced zero AV1 bytes for these valid IDRs. The hardware proof and 600-picture run therefore remain incomplete. After restoring the four-beat synthetic image, the board matched all 120 pictures at 30 fps with zero missed deadlines.

```sh
radiantc boards/avant-e/build.tcl /absolute/build-natural "$REFERENCE" natural
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/natural.py /absolute/boat-fixture boat.obu boat.csv
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/natural.py /absolute/boat-fixture boat-600.obu boat-600.csv \
  --count 600 --fps 30 --measure-transport
```

The fixture directory contains `input.hevc`, a `manifest.json` with its SHA-256 and access-unit offsets and sizes, and the independent model output `expected.obu`. The host checks each AV1 packet before proceeding and verifies the reconstructed sequence with dav1d and libaom. The optional transport control sends the same request and reply sizes through the orphan-continuation rejection path, with codec processing suppressed.

Build the integrated simulation with the same decoder and AXI interface. Pass it the software-decoded UHD NV12 sequence and the individual HEVC and expected AV1 packets in decode order.

```bash
board=boards/avant-e
scu=boards/scu200/source/rtl
verilator --cc --exe --build --assert -Wno-fatal -j 4 --top-module gop_axi_tb \
  "-GNATURAL_CODEC=1'b1" --Mdir /tmp/avant-natural -I"$board" \
  "$board/gop_axi_tb.sv" "$board/avant_natural_codec.sv" "$scu"/hevc/*.sv \
  "$scu"/common/{color_hd_spatial,entropy_step,nv12_down2,pitched_picture_io,pitched_word_ddr,scale_encode_hd,tile_bytes,tile_size_counter}.sv \
  "$PWD/$board/natural_tb.cpp"
/tmp/avant-natural/Vgop_axi_tb decoded.nv12 sim.obu packet-00.hevc expected-00.obu \
  packet-01.hevc expected-01.obu packet-02.hevc expected-02.obu
```

## ProRes 422 Standard to AV1

The `prores` image accepts progressive 3840×2160 ProRes 422 Standard with 10-bit 4:2:2 samples. Its two-lane decoder writes pitched LPDDR4 surfaces. The shared scaler and AV1 encoder return a 1920×1080 8-bit 4:2:0 key picture for each request. The build defaults to a 50 MHz codec clock, with the same FT601 and LPDDR4 clocks as the other DDR profiles.

The command-path simulation matched 24,883,200 decoded UHD NV12 bytes and 4,238 AV1 bytes from two distinct generated inputs of 93,314 and 89,264 bytes. The model injected stalls on the host and AXI interfaces. Dav1d and libaom matched both reconstructed pictures.

Radiant routed the 50 MHz bench image with zero timing errors at all three reported corners. The router estimated +0.522 ns setup slack and +0.005 ns hold slack.

```sh
radiantc boards/avant-e/build.tcl /absolute/build-prores "$REFERENCE" prores
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/natural.py --codec prores \
  /absolute/prores-fixture avant-prores.obu avant-prores.csv --count 120 --fps 5
```

On the Avant-E with FT601 negotiating USB High Speed, a 120-picture run alternating the two generated inputs matched all 254,280 AV1 bytes and both stock decoders, with zero missed 5 fps deadlines. Median host round trip was 173.85 ms. The 30 fps attempt missed its deadlines and stopped at picture 40 on a byte mismatch. A separate probe matched flat gray and blue pictures and the shared-matrix versions of the two generated inputs. It also rejected a malformed command and then recovered on the first valid picture.

A 159,362-byte UHD ProRes packet made from a cropped and padded Boat picture matches in RTL simulation. On the board, its ingress checksum matches and the decoded UHD raster checksum differs before scaling. Camera content and the plan’s 30+ fps cadence remain open.

The 100 MHz parallel profile passed 120 pictures at 30 fps with zero deadline misses and about 30.7 ms median round trip. All AV1 bytes and stock-decoder hashes matched. Longer 30 fps and 32 fps replays also matched every picture and recorded deadline misses. The speed-oriented profiles preserve the same `PROR` request and keyframe output. `prores_fast` downsamples the slice-ordered pixels before LPDDR4 and stores a 1080p surface. `prores_direct` sends those addressed pixels to the restricted keyframe encoder's block-sum RAMs and bypasses the external frame store. `prores_parallel` adds independent row and column IDCT datapaths to the direct profile. [Performance measurements and remaining work](prores-performance.md)

The fixture script creates two deterministic UHD ProRes frames and independent scaled-NV12 and AV1 oracles. Use `--mov PATH` to prepare a supported progressive UHD ProRes 422 Standard MOV instead. Each access unit must fit the 196,608-byte request. Each expected AV1 picture must fit the 16,372-byte response payload. All generated files go in the output directories.

```sh
python3 boards/avant-e/prores_fixture.py /tmp/avant-prores-fixture --include-uhd
boards/avant-e/prores_sim.sh prores /tmp/avant-prores-fixture /tmp/avant-prores-baseline
boards/avant-e/prores_sim.sh prores_fast /tmp/avant-prores-fixture /tmp/avant-prores-fast
boards/avant-e/prores_sim.sh prores_direct /tmp/avant-prores-fixture /tmp/avant-prores-direct
boards/avant-e/prores_sim.sh prores_parallel /tmp/avant-prores-fixture /tmp/avant-prores-parallel
```

For a board run, build the selected profile with `build.tcl`, check routed setup and hold in all three reported corners, and load the bitstream into SRAM as shown above. Use `natural.py --codec prores` for every profile. Set `--count 120 --fps 30` to test the 30 fps gate. The resulting CSV contains release, completion, and deadline timestamps for every verified picture.

The command is `PROR` followed by a little-endian length and one padded ProRes access unit. The reply uses the natural profile's 16,384-byte layout and `TCV1` footer. The first `PRF1` counter contains the accepted byte count in bits 17–0 and the input CRC in bits 27–18. The second counter contains width, height, flags and decoder status in bits 31–20, 19–8, 7–4 and 3–0. The third counter contains the accepted pixel word count in bits 21–0 and its CRC in bits 31–22. The baseline counts UHD NV12 raster words. The early-scale profile counts HD NV12 raster words. The direct profiles count HD words in addressed planar order. The final counters report AXI write responses and AXI read beats, both zero on the direct profiles. The host compares each returned AV1 packet with `expected.obu` and checks the decoded frame hashes with dav1d and libaom.

## Joined ProRes to AVC simulation

One Verilator instance takes compressed UHD ProRes through the parallel decoder, early downscaler, 1080p LPDDR4 surface model, and AVC I_PCM encoder. The surface reader supplies Y, Cb and Cr in macroblock order, including the replicated bottom rows that the AVC crop hides. The test drives independent stalls at the compressed input, AXI bus and AVC output. It verifies truncated-input rejection and soft-reset recovery, checks every macroblock byte and AVC picture boundary, and compares a stock H.264 decode with the independent scaled NV12 reference.

```sh
python3 boards/avant-e/prores_fixture.py /tmp/avant-prores-avc-fixture
boards/avant-e/prores_avc_sim.sh /tmp/avant-prores-avc-fixture /tmp/avant-prores-avc-replay
```

The generated fixture produced two AVC pictures of 3,149,790 bytes each. The joined replay matched 6,299,580 AVC bytes and 6,220,800 visible NV12 bytes. With the test's deterministic stalls, the first picture completed after 22,340,035 cycles and the second followed after 19,513,551 cycles. A separate replay of the 159,362-byte cropped and padded Boat input matched 3,149,790 AVC bytes and all 3,110,400 visible NV12 bytes. Use the chunked FT601 runner below to replay complete access units on the board.

## Joined AVC to HEVC simulation

The native 1080p route streams padded Y, Cb and Cr samples in macroblock order from the AVC I_PCM decoder into a reusable HEVC Main I_PCM encoder. Each output picture carries VPS, SPS, PPS and one IDR slice. The coded raster is 1920×1088, with an eight-line bottom crop. The encoder restarts arithmetic coding after each PCM block and applies Annex B emulation prevention. Its input contract uses a picture commit after the last sample. The joined wrapper gets that commit from the validated AVC tail. An input error aborts the partial HEVC access unit before its end marker, and the receiver discards the partial output.

```sh
boards/avant-e/avc_hevc_sim.sh /tmp/avant-avc-hevc-replay
```

The test generates three distinct native 1080p inputs with bytes that require Annex B emulation prevention, then drives independent input and output stalls. It checks output stability under backpressure, truncated AVC rejection, invalid tail rejection and reset recovery. The 11,638,230-cycle replay matched 9,449,533 HEVC bytes against the bitstream oracle. FFmpeg decoded all three pictures to 9,331,200 byte-exact visible NV12 bytes. A separate replay of the 1080p Boat crop also matched every HEVC byte and decoded pixel. The approximately 3.15 MB access units use the chunked FT601 runner below.

## I_PCM hardware replay

Build `avc_hevc` for the native 1080p route in the FT601 clock domain. Build `prores_avc` for the UHD ProRes decoder, early downscaler, and LPDDR4-backed AVC route. The latter uses the system clock argument. Load each timing-closed image with the SRAM programmer above and point the runner at the corresponding simulation fixture directory.

```sh
radiantc boards/avant-e/build.tcl /tmp/build-avc-hevc "$REFERENCE" avc_hevc
radiantc boards/avant-e/build.tcl /tmp/build-prores-avc "$REFERENCE" prores_avc 50

PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/stream_replay.py avc_hevc \
  /tmp/avant-avc-hevc-replay /tmp/avant-board.hevc --test-rejection
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/stream_replay.py prores_avc \
  /tmp/avant-prores-avc-replay /tmp/avant-board.h264 --test-rejection
```

The `XFR1` request starts with a four-byte command and a little-endian descriptor. Bits 15–0 carry up to 8,192 payload bytes, bit 16 marks the last chunk of a picture, and bit 17 requests reset with an empty payload. Pad incoming data to a 32-bit word. A 16,384-byte reply contains up to 16,368 payload bytes followed by zero padding and a 16-byte footer. The footer contains the route tag (`HVC1` or `AVC1`), flags, payload byte count, and a rolling sequence number. The five flags, in ascending order, indicate picture end, pending input, codec error, online, and rejected descriptor. An empty exchange resumes pending input or drains output. The host concatenates the valid windows and discards incomplete pictures on error. The runner compares AVC or HEVC bytes and decodes the captured stream with FFmpeg for the pixel check.

On the Avant-E at USB High Speed, `avc_hevc` matched 9,449,533 HEVC bytes and 9,331,200 visible NV12 bytes from three generated 1080p pictures. The Boat crop matched 3,149,843 HEVC bytes and 3,110,400 visible NV12 bytes. The generated pictures completed in 276–280 ms each. The route rejected a truncated AVC picture and recovered before the exact replay. Routed setup and hold passed all reported corners.

On the same bench, the 50 MHz `prores_avc` image rejected a truncated ProRes packet and then matched 6,299,580 AVC bytes and 6,220,800 visible NV12 bytes for two generated UHD ProRes inputs. The two requests completed in 337 and 339 ms. The Boat ProRes crop produced the same mismatched AVC access unit in two hardware replays. It decoded with 256,634 differing visible samples. The generated pair passed again after the Boat test, and the joined RTL replay of the Boat input remains exact. Routed setup and hold passed all reported corners.

The 100 MHz four-beat HEVC → AV1 control also passed 120 generated pictures at 30 fps with zero missed deadlines during the same bench session. Its median host round trip was 25.26 ms.

The mailbox regression tests unaligned chunk lengths, 512-byte FT601 packet boundaries, stalls, a full reply, a rejected overlapping request, and poll-to-completion.

```sh
verilator --cc --exe --build --assert -j 2 --top-module avant_stream_mailbox \
  -GIDLE_CYCLES=32 --Mdir /tmp/avant-stream-mailbox \
  "$PWD/boards/avant-e/avant_stream_mailbox.sv" "$PWD/boards/avant-e/stream_mailbox_tb.cpp"
/tmp/avant-stream-mailbox/Vavant_stream_mailbox
```

### ProRes to AVC over a packed USB link

The `prores_avc_fast` image uses a registered ProRes payload handshake and two on-chip macroblock-row buffers. The FPGA reads the completed strip in AVC sample order while it fills the other strip. It prefetches the next word during serialization and holds the final AVC byte until the ProRes decoder commits the picture. The FPGA generates the same complete AVC I_PCM stream as the LPDDR4-backed image. The `AVR1` transport packs the stream losslessly for USB. A literal byte other than `FF` stands alone. An `FF` marker carries a nonzero run length and the repeated value. The host unpacks it before checking the AVC bytes and independently decoding the captured frames.

```sh
boards/avant-e/prores_avc_sim.sh /tmp/avant-prores-avc-fixture /tmp/avant-avc-strips strips
radiantc boards/avant-e/build.tcl /tmp/build-prores-avc-fast "$REFERENCE" prores_avc_fast 100
cc -O3 -shared -fPIC boards/avant-e/stream_unpack.c -o /tmp/stream_unpack.so
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/stream_replay.py prores_avc_fast \
  /tmp/avant-prores-avc-replay /tmp/avant-packed-board.h264 --chunk 32768 \
  --unpacker /tmp/stream_unpack.so --count 120 --fps 20
```

Load the timing-closed fast image before running the host command. The standard Python unpacker is used when `--unpacker` is omitted. The fast image accepts up to 32,768 compressed input bytes per exchange. Reply windows remain 16,384 bytes with the existing footer.

The prefetched strip simulation passed both generated pictures under deterministic stalls in 3,616,879 and 3,607,170 cycles. The Boat crop also matched in RTL. The packing RTL and both host unpackers round-tripped the first 3,149,790-byte AVC picture through 97,950 wire payload bytes. Packing gain depends on the input content.

The 100 MHz image passed final setup and hold at all three reported timing corners. On USB High Speed (480 Mb/s), the alternating generated pair passed a 120-picture run at 20 fps with zero missed deadlines. Each picture returned 97,950 bytes of packed payload and reconstructed exactly 3,149,790 AVC bytes. Physical reply windows totaled 114,688 or 131,072 bytes per picture, including padding and metadata. A separate 600-picture run also passed at 20 fps with zero missed deadlines, 1,889,874,000 exact AVC bytes and 1,866,240,000 verified visible NV12 bytes. Its host latency was 39.3 ms median, 40.4 ms p99 and 41.3 ms maximum. The board rejected a truncated ProRes picture and recovered. The Boat capture reproduced the earlier hardware mismatch byte for byte.

### Faster ProRes to AVC replay

The 100 MHz byte-wide image preserved all AVC bytes and stock-decoded pixels in three 600-picture High Speed runs. Each run alternated the same two generated UHD ProRes inputs.

| Requested rate | Delivered rate | Missed deadlines | Median round trip | P99 round trip |
| --- | ---: | ---: | ---: | ---: |
| 22 fps | 22.0008 fps | 0 | 39.1 ms | 40.3 ms |
| 23 fps | 23.0007 fps | 0 | 39.2 ms | 40.4 ms |
| 24 fps | 24.0007 fps | 2 | 39.2 ms | 40.4 ms |

The `prores_avc_wide` profile accepts up to two AVC bytes per cycle in the USB packer. The encoder emits one or two bytes depending on syntax and Annex B escaping. The joined RTL replay matched the generated pair, at 2,855,639 and 2,845,893 cycles per picture. The cropped and padded Boat frame took 3,312,937 cycles and matched the AVC and pixel oracles. The serializer also passed an independent fixture with four emulation-prevention sequences.

The wide image passed routed setup and hold at all three timing corners at 100 MHz. The replay used the same generated pair and USB High Speed link. Every run matched the AVC stream and stock-decoded NV12 pixels. The packed payload was 97,950 bytes per picture. Each 600-picture trial matched 1,889,874,000 AVC bytes and 1,866,240,000 visible NV12 bytes.

| Requested rate | Pictures | Delivered rate | Missed deadlines | Median round trip | P99 round trip |
| --- | ---: | ---: | ---: | ---: | ---: |
| 26 fps | 600 | 26.0013 fps | 0 | 34.4 ms | 35.5 ms |
| 27 fps | 600 | 27.0018 fps | 3 | 34.2 ms | 35.5 ms |
| 28 fps | 600 | 28.0010 fps | 90 | 34.2 ms | 35.4 ms |
| 30 fps | 120 | 28.5175 fps | 120 | 34.0 ms | 35.4 ms |

These runs used 32,768-byte input chunks. At a 30 fps target, 60-picture trials with 16,384- and 24,576-byte chunks delivered 27.06 and 28.05 fps respectively, with all deadlines missed in both trials.

```sh
boards/avant-e/prores_avc_sim.sh /tmp/avant-prores-avc-fixture /tmp/avant-avc-wide wide
radiantc boards/avant-e/build.tcl /tmp/build-prores-avc-wide "$REFERENCE" prores_avc_wide 100
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/stream_replay.py prores_avc_fast \
  /tmp/avant-prores-avc-replay /tmp/avant-wide-board.h264 --chunk 32768 \
  --unpacker /tmp/stream_unpack.so --count 120 --fps 30
```

For the Boat crop, descriptor bit 18 on the wide image requests the fixed trace at decoded luma coordinates (1168, 648). A `--trace FILE` replay of the single-picture fixture saves 260 bytes before verifying the AVC output. The trace contains two validity bits, 64 signed entropy coefficients and 64 IDCT samples before scaling. Run `prores_block_trace.py RTL_TRACE BOARD_TRACE` to compare the board file with `capture.h264.trace` from the joined simulator. FFmpeg's independent 10-bit ProRes decode matched that raw 8×8 RTL block. The board and RTL agreed on 63 of 64 coefficients. The first AC coefficient (row 0, column 1) was +4 on the board and −4 in RTL. The board's IDCT pixels equal the RTL block rotated 180°. The discrepancy is already present in the coefficients entering the IDCT and the underlying hardware cause remains open.

#### Entropy lanes and transport profiling

`PRORES_DECODER_LANES=2` or `3` selects the worker count in `prores_avc_sim.sh`. Set `PRORES_DIRECT_STREAM=0` to test buffered slice capture. The default is direct slice feed. The test reports stage cycles, compares AVC bytes with the oracle and compares FFmpeg-decoded pixels. The 100 MHz totals below are simulator clocks for the complete fixture with deterministic stalls.

| Fixture | Pictures | Direct, 2 lanes | Direct, 3 lanes | Buffered, 2 lanes | Buffered, 3 lanes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Generated control | 2 | 5,701,532 | 5,701,547 | 5,701,491 | 5,701,553 |
| Boat crop | 1 | 3,312,937 | 3,312,857 | 3,312,787 | 3,312,686 |
| Generated texture, about 2.61 MB ProRes per picture | 2 | 19,565,534 | 19,557,113 | 18,613,731 | 18,571,000 |

All twelve runs passed the byte and pixel checks. The Boat block trace was identical across all four simulator configurations. With buffered texture input, the third lane cut reconstruction wait from about 1.89 million to 0.41 million cycles per picture while downstream sample stalls rose from 4.36 million to 5.81 million. Buffered capture saved 4.87% at two lanes on texture. The packed texture output still averaged about 3.12 MB per picture. The generated control spent 2.81 million clocks per picture in reconstruction with either lane count.

Generate the two-picture texture fixture with the same FFmpeg build for an exact cycle comparison.

```sh
ffmpeg -nostdin -v error -xerror -filter_threads 1 -f lavfi \
  -i 'testsrc2=size=3840x2160:rate=30,noise=alls=14:allf=t+u:all_seed=12345' \
  -frames:v 2 -c:v prores_ks -threads 1 -profile:v standard -mbs_per_slice 8 \
  -qscale:v 11 -pix_fmt yuv422p10le /tmp/avant-texture.mov
python3 boards/scu200/source/tests/prepare_capture.py prores /tmp/avant-texture.mov /tmp/avant-texture
mv /tmp/avant-texture/input.bin /tmp/avant-texture/input.prores
```

Use `--observe-host` on the current image for matching disk and RAM replays. Collect output files on the respective filesystem and keep per-picture JSON on disk. A 600-picture AVC capture needs about 1.89 GB, so a container running the RAM test needs a sufficiently large tmpfs. The read-wait field includes any FPGA work during the USB read. The AV1 `natural.py --observe-host` adds capture-write timing to its CSV.

```sh
python3 boards/avant-e/ft601_link.py --require-superspeed
PRORES_DECODER_LANES=3 PRORES_DIRECT_STREAM=0 \
  boards/avant-e/prores_avc_sim.sh "$PRORES_FIXTURE" /tmp/avant-avc-buffered-three wide
radiantc boards/avant-e/build.tcl /tmp/build-prores-avc-profile2 "$REFERENCE" prores_avc_profile2 100
```

There is also a `prores_avc_profile3` build. The diagnostic profiles retain the wide serializer and Boat trace. After output commit, descriptor bit 19 requests the last picture's `PRF1` counters. The reply contains elapsed FPGA clocks, active clocks for three entropy lanes, input starvation, reconstruction activity and wait, and sample and packed-byte stalls. The extra exchange follows each timed picture and stays outside its round trip. Run counter readback separately from cadence tests.

```sh
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/stream_replay.py prores_avc_fast \
  "$REPLAY_FIXTURE" /tmp/avant-avc-profile.h264 --chunk 32768 \
  --unpacker /tmp/stream_unpack.so --observe-host --device-profile --count 2
```

Both 100 MHz lane experiments passed routed setup and hold and returned the generated pair byte-exact, with exact stock-decoded pixels. Each also reproduced the prior Boat AVC hash and the same coefficient trace. The texture packet completed in about 213 ms on both images and returned the same AVC on both, which differed from the RTL oracle. These stage times overlap and describe one diagnostic replay per image.

| Fixture | Lanes | FPGA elapsed | Parser waiting for input | Reconstruction waiting for a slice |
| --- | ---: | ---: | ---: | ---: |
| Generated pair | 2 | 31.35–31.97 ms | 3.01–3.50 ms | 1.56–1.98 ms |
| Generated pair | 3 | 31.47–32.17 ms | 3.22–3.74 ms | 1.63–2.00 ms |
| Boat crop | 2 | 39.45 ms | 7.49 ms | 7.34 ms |
| Boat crop | 3 | 39.74 ms | 7.85 ms | 7.27 ms |
| First texture picture | 2 | 208.10 ms | 112.05 ms | 176.66 ms |
| First texture picture | 3 | 208.77 ms | 112.69 ms | 177.14 ms |

For the generated pair both images spent 28.11 ms per picture in reconstruction with no reconstructed-sample stalls. The joined simulation waited about 0.006 ms per picture for a slice. An experimental mailbox let the decoder read words already written to the request buffer while the rest of the USB chunk arrived. Its stalled mailbox test passed and its second placement passed all three timing corners. On hardware it rejected the first valid 93,314-byte ProRes picture at 8,192-, 24,576- and 32,768-byte chunk sizes. The wide staged image passed the same generated control on the same port after rollback, including rejection and reset recovery. The published build profiles use staged chunk capture.

At a 30 fps offer, the staged two-lane control verified all 600 pictures on each storage path and missed every deadline. It delivered 28.12 fps with RAM capture and 28.29 fps with disk capture. RAM and disk p99 request-to-readable times were 35.37 ms and 35.81 ms, well above 33.33 ms. The first picture took about 35.6 ms from scheduled release to readable output on both paths even though it was submitted within 11 µs of release. A deeper packet queue alone cannot shorten that first picture's service time. For the first texture picture, the physical request and reply traffic would require 78.5 MB/s inbound and 98.3 MB/s outbound at 30 fps, each above the raw High Speed line rate.

The first move to USB-C enumerated at 480 Mb/s on `7-1`. On that connection the wide image verified all 600 generated pictures offered at 26 fps, delivered 24.94 fps and missed 598 deadlines. Changing to a SuperSpeed data cable on the same receptacle enumerated the FT601 at **5,000 Mb/s** on `8-1`. The original wide image's first 16 KiB SDK read timed out after 512 bytes. Reading 512-byte packets individually drained the reply and returned an invalid footer on a fresh replay. Confirm negotiated speed and an exact application reply before measuring end-to-end throughput.

The `avc_hevc_superspeed` and `prores_avc_superspeed` experiments use 1,024-byte FT601 transmit boundaries inside the same 16 KiB XFR1 reply windows. Verilator verified the boundaries, payload, footer, sequence, reset and stalls for both packet sizes. Both variants closed routed setup and hold. The FT601 stopped re-enumerating after a targeted USB reset and Linux reported address timeouts. A port-only recovery left the port enabled and the device was still absent. The timing-qualified wide image was restored in SRAM. A board power cycle restored enumeration at 5 Gb/s, and the SuperSpeed ProRes → AVC image rejected a truncated packet and returned the generated pair byte-exactly. It matched all 120 outputs and decoded pixels in a paced 30 fps run, delivered 28.89 fps, and missed 120 deadlines. Check the physical link before loading an experimental image. Replay the normal route fixture with `--observe-host` to measure request and reply bytes and host-readable cadence after a byte-exact smoke test. [Control results](quality-rtl-results.json)

```sh
python3 boards/avant-e/ft601_link.py --require-superspeed
radiantc boards/avant-e/build.tcl /tmp/avant-avc-hevc-usb3 "$REFERENCE" avc_hevc_superspeed
radiantc boards/avant-e/build.tcl /tmp/avant-prores-avc-usb3 "$REFERENCE" prores_avc_superspeed 100
```

## Output quality checks

`quality.py` runs offline against 1920×1080, 8-bit 4:2:0 output at 30 fps. Supply matching visible frames in presentation order. The reconstruction gate checks every sample against an exact oracle and reports PSNR and SSIM. The delivery gate decodes both elementary streams with stock FFmpeg, checks the geometry and frame counts, and scores both against the same planar source. Run one comparison per approved holdout and bitrate. Use FFmpeg and FFprobe from the same build, and the [Netflix VMAF 3.0.0 CLI](https://github.com/Netflix/vmaf/releases/tag/v3.0.0). [Avant output quality gates and baseline measurements](../../docs/avant-e-hardware-demo-plan.md#output-quality-gates)

```sh
# I_PCM example. Use the independent encoder reconstruction as the oracle for lossy output.
ffmpeg -nostdin -v error -xerror -f h264 -i capture.h264 \
  -fps_mode passthrough -pix_fmt nv12 -f rawvideo capture.nv12
python3 boards/avant-e/quality.py reconstruction oracle.nv12 capture.nv12 > reconstruction.json

# Use the bitrate declared for this 1080p30 operating point.
python3 boards/avant-e/quality.py delivery scaled-source.yuv capture.obu software-anchor.obu \
  --codec av1 --target-kbps "$TARGET_KBPS" > quality.json
```

The delivery reference is raw planar `yuv420p`. `--codec avc` and `--codec hevc` accept Annex B elementary streams. Match input frames, crop, color interpretation and latency settings in the fixture and anchor commands. The tool checks sample counts and decoded geometry. Source timing and encoder latency come from the fixture and encoder receipts. Exit status `0` means the gate passed, `1` means the measurements failed a gate and `2` means the measurement could not complete. Keep the JSON summaries with the replay receipt and keep captures and raw rasters local.

### Camera development fixtures

Use the SCU200 four-scene work directory containing `fixture-Boat`, `fixture-FoodMarket`, `fixture-DinnerScene` and `fixture-RollerCoaster`. Its fixtures use ProRes 422 Standard, cropped from the original 4096×2160 Netflix open clips to 3840×2160. The fixture builder checks the compressed source and independent scaled plane hashes before selecting every second picture of each 60 fps source. The supplied manifest records hashes, the chosen indices and the measured development outcomes. [SCU200 source preparation](https://github.com/AEW2015/Transcodium/blob/6b1e430b54b2456a7527865dcdab995ea99c9de7/docs/scu200-streaming-prores.md#four-distinct-uhd-scenes) · [Frozen fixture and results](quality-holdout-results.json)

```sh
python3 boards/avant-e/quality_camera_fixture.py "$SCU200_FIXTURES" /tmp/avant-camera
boards/avant-e/prores_avc_sim.sh /tmp/avant-camera /tmp/avant-camera-avc wide
boards/avant-e/avc_hevc_sim.sh /tmp/avant-camera-hevc /tmp/avant-camera/scaled.nv12

python3 boards/avant-e/quality_anchor.py reference "$SCU200_FIXTURES/fixture-Boat" /tmp/boat.yuv \
  --source-fps 60 --indices 0 2 4 6 8 10
python3 boards/avant-e/quality_anchor.py anchor /tmp/boat.yuv /tmp/boat-anchor.obu \
  --codec av1 --target-kbps 6000 --gop 1 > /tmp/boat-anchor.json
```

The anchor search selects the nearest measured bitrate among the tried CRFs before running any quality metric. Its JSON records the selected FFmpeg invocation and any missed bitrate tolerance. The 6,000 kb/s all-key point is a development control. Declare a delivery point and latency class before scoring the hardware candidate.

### Texture-preserving AV1 development

Build the frozen fixture as above, then replay the production ProRes decoder and scaler into the 32×32 luma projection. The test checks every visible luma sample, coefficient and luma AC quantizer result with and without stalls. Each `packet-NNNN.dct` contains 130,560 signed little-endian 16-bit coefficients in raster block order, with the 8×8 frequency rows inside each block. The model takes the coefficient files in the same presentation order as its planar reference. Use a static PIC libaom archive and the AV1 specification HTML with the AV1 range-coding tables.

```sh
bash boards/avant-e/av1_luma_transform_sim.sh /tmp/avant-dct --fixture /tmp/avant-camera
cat /tmp/avant-dct/coefficients/packet-000{0,1,2,3,4,5}.dct > /tmp/boat.dct
bash boards/avant-e/quality_intra.sh "$LIBAOM_STATIC" "$AV1_SPEC_HTML" /tmp/boat.yuv \
  /tmp/boat-intra --tiles 2 --qindex 228 --luma-coefficients /tmp/boat.dct

python3 boards/avant-e/quality_anchor.py anchor /tmp/boat.yuv /tmp/boat-low-delay.obu \
  --codec av1 --target-kbps 6000 --gop 6 --max-reference-frames 3 --av1-cbr-buffer-ms 200
```

The model uses software for AV1 prediction, reconstruction and entropy coding. The two stock decoders compare the whole model raster byte for byte. The benchmark uses the same source pictures for the model and anchors. Keep the coefficient dumps, captures, rasters and bitstreams local.

Run `boards/avant-e/quality_ideal_dct.sh HOLDOUT_DIRECTORY OUTPUT_DIRECTORY VMAF_CLI` to compare unquantized luma projections with the same source chroma on Boat and FoodMarket. The input directory uses `Boat/post-prores-reference.yuv` and `FoodMarket/post-prores-reference.yuv`, prepared by the reference command above.

For an expanded-frequency encode, use `--keep 16` with the software projection in `quality_intra.sh`. The `--luma-coefficients` import accepts the existing 8×8 RTL layout.

To reproduce the fastest joined RTL timing, set `AVANT_PRORES_LANES=3 AVANT_PRORES_DIRECT_STREAM=0` on the transform simulation command. This uses per-worker compressed-slice RAM. Set `AVANT_PRORES_BUFFER_PAYLOAD=1` to try the two-byte input skid buffer with the default direct feed. [Cycle measurements and stall counters](quality-rtl-results.json)

### Chunked ProRes to AV1

The `prores_av1_stream` and `prores_av1_superspeed` images use the restricted flat-block encoder with up to 5 MiB of compressed ProRes input per picture. Both send up to 32 KiB per input exchange and return fixed 16 KiB XFR1 windows tagged `AV11`. The host accumulates output across windows. The two profiles use 512- and 1,024-byte transmit boundaries respectively. Probe USB mode and verify an application replay before testing cadence.

Use `prores_av1_buffered3` for the SuperSpeed profile with three entropy workers and per-worker slice RAM. The host uses `prores_av1_stream` for all AV11 images. To replay all frozen camera pictures, run `python3 boards/avant-e/prores_fixture.py /tmp/avant-av11-camera --chunked --camera-fixture /tmp/avant-camera` and pass that output directory to the host runner.

```sh
python3 boards/avant-e/prores_fixture.py /tmp/avant-av11 --chunked --mov "$PRORES_MOV"
bash boards/avant-e/prores_av1_stream_sim.sh prores_av1_buffered3 /tmp/avant-av11 /tmp/avant-av11-rtl
radiantc boards/avant-e/build.tcl /tmp/build-avant-av11 "$REFERENCE" prores_av1_buffered3 100
python3 boards/avant-e/ft601_link.py --require-superspeed
# Run after checking routed timing and loading the image into SRAM.
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/stream_replay.py prores_av1_stream \
  /tmp/avant-av11 /tmp/avant-av11-board.obu --test-rejection --observe-host
```

Omit `--mov` on the chunked fixture command for the generated transport control. Its checkerboard yields a 24,366-byte AV1 access unit and exercises two payload windows. The 16 KiB physical window and small control replies still apply to each exchange.

The 100 MHz `prores_av1_buffered3` image passed all three timing corners with +0.136 ns worst setup and +0.014 ns worst hold slack. The 100 MHz direct-feed SuperSpeed build missed setup on the entropy feedback path to the mailbox's staging RAM.

Set `AVANT_AV11_SLOW_LINK=1` on the AV11 simulation command to model one 32-bit word every 110 ns at the 100 MHz reference clock, with an extra 30 µs gap per exchange.

The opt-in `prores_av1_buffered3_diag` profile holds the first decoder fault until reset. The `AVD1` reply contains the accepted input length, CRC-32 and first eight bytes, the decoder status, and the decoder and video error flags. The extended reply includes the first slice anomaly's descriptor, scratch bytes written, read requests, bytes consumed by entropy, and the write and entropy prefix CRC-32 values. For a worker that returns success, a byte-count or CRC mismatch also records a slice anomaly. This lets the host distinguish a scratch transfer error from a later reconstruction difference. The host compares both prefixes with the named slice in the submitted ProRes packet. Verilator tests malformed and truncated packets, an injected first-slice entropy error, status readback before reset, and exact recovery with a valid stream.

The 84-byte `AVD1` reply also reports the first eight registered scratch bytes handed off to entropy or the spill buffer, and the first eight bytes accepted by entropy. The first two scratch bytes now come from slice-head registers. The two spill masks mark which scratch bytes entered the spill buffer and which entropy bytes came from it. Bit zero corresponds to byte zero in each prefix. The host reports the first differing offset within each captured prefix. It also accepts the earlier 40- and 64-byte replies.

At 100 MHz the diagnostic image passed routed timing and matched all 27 source lengths, prefixes and CRC-32 values over the 5 Gb/s link. It returned slice-worker errors on the generated and camera fixtures. The SuperSpeed AVC control was restored and passed the exact two-picture smoke test after diagnosis. [Hardware readback and timing](quality-rtl-results.json)

The subsequent scratch read guard cleared the 27 decoder errors. Adding slice-head registers and successful-slice CRC diagnostics produced the same 27 AV1 outputs byte for byte, with no scratch count or CRC anomalies reported. The two simple generated pictures matched the oracle and recovered after a truncated input. The checkerboard and 24 camera pictures still have decoded sample differences. [Scratch fix and replay measurements](quality-rtl-results.json)

```sh
radiantc boards/avant-e/build.tcl /tmp/build-avant-av11-diag "$REFERENCE" prores_av1_buffered3_diag 100
# Run after checking routed timing and loading the diagnostic image into SRAM.
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/av11_diag.py /tmp/avant-av11-camera --count 1
```

For a full regression after changing the scratch RAM schedule, prepare the three generated pictures with `prores_fixture.py /tmp/avant-av11-generated --chunked` and replay both fixture directories with `av11_diag.py`. Each result must report `"exact": true`. Then run `stream_replay.py` on both directories with `--test-rejection --observe-host` to verify decoded pixels and measure round-trip latency. Add `--fps 30` to the camera replay to count deadline misses against the delivery target.

The 120-byte diagnostic reply appends nine fingerprints in Y, Cb, Cr order for each of three stages. They cover the coefficients read for IDCT, reconstructed 10-bit samples, and scaled 8-bit samples accepted by the AV1 encoder. Pass `--rtl-log` with the Verilator log from the same fixture and picture order to compare the stages. The 100 MHz board comparison found the first differences in checkerboard chroma coefficients and all coefficient planes of the 24 camera pictures. Both simple controls matched at every stage. [Stage trace results](quality-rtl-results.json)

The unified VLC codeword and AC sign alignment corrected the mapped coefficient sign. The 100 MHz diagnostic image matched all 27 AV1 outputs, all stage fingerprints and both stock decoders in the board replay. The fixed-window camera run delivered 10.97 fps over the 5 Gb/s USB link. [Hardware correction and timing](quality-rtl-results.json)

Reproduce the FT601 receive-path limit with the same board reference used for Radiant.

```sh
bash boards/avant-e/ft601_rx_cdc_sim.sh "$REFERENCE" /tmp/avant-ft601-rx
```

The ideal-source RTL test matched 5 million words and their byte enables while varying the phase between the FT601 and system clocks. The bridge accepted a word every 105 ns, equivalent to 38.10 MB/s of full words. That gives the tested full-size AV11 camera requests a 47.89–48.19 ms ingress floor through this clock-domain handshake.

The experimental `prores_av1_fast_ingress` image uses a 16-word receive FIFO and feeds the ProRes parser from committed staging groups while the USB request arrives. It still accepts ordinary 16 KiB replies. Descriptor bit 20 requests a 1 KiB reply with the same 16-byte footer. Use `--compact-replies` in the host replay for this option, and run `--device-profile` separately to collect cycle counters. `AVANT_AV11_FAST_LINK=1` on the RTL replay models 15 ns receive words, 110 ns transmit words and a 30 µs host gap. The 24 camera pictures matched both decoders in that model and took 32.17–35.83 ms per picture at the 100 MHz reference clock. [Transport RTL measurements](quality-rtl-results.json)

Run `ft601_rx_cdc_sim.sh "$REFERENCE" OUTPUT mailbox` and `ft601_rx_cdc_sim.sh "$REFERENCE" OUTPUT fifo` with distinct output directories to compare both receive crossings. The FIFO accepted one word every 15 ns at all ten tested clock phases and preserved byte enables and word order through backpressure, pointer wrap and reset.

The `prores_av1_burst` experiment adds a transmit FIFO, a prefetched staging word, and up to 262,140 input bytes per request. Descriptor bit 21 interprets the low 16 bits as a count of 32-bit words. Unaligned tails use the original byte-count descriptor. The host option `--full-output-drain` switches to 16 KiB replies after the first AV1 payload to reduce the remaining USB exchanges. In the 15 ns receive and transmit model with a 30 µs host gap, all 24 camera pictures matched and the slowest completed in 33.04 ms with full output drain. The checkerboard stress picture took 39.60 ms.

Build `prores_av1_burst_regout` for the registered-FIFO hardware variant. It captures each FIFO word in the receiving domain and retains one extra word per direction. The independent clock crossings have 10 ns datapath bounds. Hold checks within each domain and the FT601 I/O timing constraints remain active. This variant passed all three routed timing corners at 100 MHz.

Over the 5 Gb/s FT601 link, all three generated and 24 camera outputs matched the AV1 oracle byte for byte and decoded with libdav1d and libaom. The camera sweep reached 29.41 fps unpaced with 128 KiB requests and full output drain. At a 30 fps release rate, the board delivered 29.10 fps with a 36.58 ms p99 round trip and missed all 120 release deadlines. At 27 fps it missed 3 of 600. Separate device counters show a median 2.41 ms waiting for input and 2.15 ms waiting for entropy during reconstruction. [Routed timing, counters and cadence](quality-rtl-results.json)

The revised burst mailbox waits up to 1.31 ms for output after passing the final input byte to the decoder. It returns immediately when the reply fills or the picture completes. With 262,140-byte requests, all 600 camera outputs matched at 29.52 fps unpaced and 36.02 ms p99. The 27 fps paced run returned 600 exact outputs with zero missed deadlines. At a 30 fps release rate the board delivered 29.58 fps and missed all 600 deadlines. [Physical replay and matched RTL comparison](quality-rtl-results.json)

```sh
AVANT_AV11_FAST_LINK=1 AVANT_AV11_FAST_TX=1 AVANT_AV11_CHUNK=262140 AVANT_AV11_FULL_OUTPUT_DRAIN=1 \
  bash boards/avant-e/prores_av1_stream_sim.sh prores_av1_burst /tmp/avant-av11-camera /tmp/avant-burst-rtl
bash boards/avant-e/ft601_tx_cdc_sim.sh "$REFERENCE" /tmp/avant-ft601-tx fifo-registered
radiantc boards/avant-e/build.tcl /tmp/build-avant-burst "$REFERENCE" prores_av1_burst_regout 100
# Run the following after checking routed timing and loading the burst image.
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/stream_replay.py prores_av1_stream \
  /tmp/avant-av11-camera /tmp/avant-burst-board.obu --compact-replies --full-output-drain \
  --chunk 262140 --test-rejection --observe-host --fps 30 --count 600
# Add --device-profile to a separate unpaced replay to collect FPGA counters.
```

The `prores_av1_burst_batch` profile uses descriptor bit 22 for intermediate chunks that carry data without a reply. The last chunk gets the usual checked footer, which also reports any earlier protocol or codec error. The host can write all framed chunks in one transfer or write them separately with `--batch-input separate`. After a short USB write, restore the stream before replaying because the FPGA may still be waiting for bytes from that request.

On the 100 MHz board image, separate 65,532-byte writes returned all 600 camera pictures at 30.77 fps unpaced. At 29 fps they met all 600 deadlines with a 33.87 ms p99 release-to-readable latency. The 30 fps release run delivered 600 exact pictures at 30.00 fps with 212 missed deadlines. Aggregate USB writes reached 29.91 fps unpaced at the same request size. [Same-image replay and device counters](quality-rtl-results.json)

At 108.108 MHz, the batched image returned 600 byte-exact camera pictures at 30 fps with zero misses under the 33.33 ms deadline. Release-to-readable latency was 29.80 ms median, 31.23 ms p99 and 31.60 ms maximum. The same configuration reached 33.37 fps unpaced across 600 pictures. All three generated pictures and all 24 distinct camera pictures matched the oracle and both stock decoders. Radiant reported +0.611 ns setup and +0.061 ns hold margin. The first SRAM load failed its CRAM DONE check, and the same bitstream loaded successfully on retry. [108 MHz hardware measurements](quality-rtl-results.json)

```sh
bash boards/avant-e/av11_batch_mailbox_sim.sh /tmp/avant-batch-mailbox
AVANT_AV11_FAST_LINK=1 AVANT_AV11_FAST_TX=1 AVANT_AV11_CHUNK=262140 \
  AVANT_AV11_FULL_OUTPUT_DRAIN=1 AVANT_AV11_BATCH_INPUT=1 \
  bash boards/avant-e/prores_av1_stream_sim.sh prores_av1_burst_batch /tmp/avant-av11-camera /tmp/avant-batch-rtl
radiantc boards/avant-e/build.tcl /tmp/build-avant-batch "$REFERENCE" prores_av1_burst_batch 108.108
# Check routed timing before loading the image into SRAM.
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/stream_replay.py prores_av1_stream \
  /tmp/avant-av11-camera /tmp/avant-batch-board.obu --chunk 65532 --compact-replies \
  --full-output-drain --batch-input separate --test-rejection --observe-host --fps 30 --count 600
```

For the ten-minute RAM-backed trial, place the AV1 capture and JSON lines on a tmpfs with 320 MiB available. The replay validates the encoded bytes in order during capture and verifies both stock decoders afterward.

```sh
PYTHONPATH="$REFERENCE/host" python3 boards/avant-e/stream_replay.py prores_av1_stream \
  /tmp/avant-av11-camera /capture/avant-32.obu --chunk 65532 --compact-replies \
  --full-output-drain --batch-input separate --observe-host --fps 32 --playout-ms 50 --count 19200 \
  > /capture/avant-32.jsonl
```

Both ten-minute runs delivered 19,200 byte-exact outputs at 32 fps. The 50 ms playout budget was missed 483 times with disk and 153 times with RAM. The RAM-backed run had 49.47 ms p99 latency and queued at most one released picture. Capture writes peaked at 0.174 ms in RAM, compared with 348 ms on disk. [Disk and RAM replay results](quality-rtl-results.json)

## Simulate

From the repository root, use Verilator 5, a C++ compiler and FFmpeg with dav1d and libaom. This tests the command interface and codec against the same fixture with reproducible ingress and egress stalls.

```bash
python3 boards/avant-e/demo.py prepare /tmp/avant-idrs
verilator --cc --exe --build --assert -j 4 --top-module avant_codec_protocol \
  --Mdir /tmp/avant-verilator -I"$PWD/boards/agilex5/quartus/design/codec" \
  "$PWD/boards/avant-e/avant_codec_protocol.sv" "$PWD/boards/avant-e/protocol_tb.cpp" \
  "$PWD/boards/avant-e/scaler_fifo_check.sv"

inputs=()
for picture in /tmp/avant-idrs/*.hevc; do
  inputs+=("$picture" "${picture%.hevc}.obu")
done
/tmp/avant-verilator/Vavant_codec_protocol avant-sim.obu "${inputs[@]}"
python3 boards/avant-e/demo.py verify avant-sim.obu
```

To exercise the production reference-surface adapter against an AXI memory model with independent channel stalls:

```bash
python3 boards/avant-e/demo.py prepare-gop /tmp/avant-gop
verilator --cc --exe --build --assert -j 4 --top-module gop_axi_tb \
  --Mdir /tmp/avant-gop-verilator -I"$PWD/boards/avant-e" \
  -I"$PWD/boards/agilex5/quartus/design/codec" -CFLAGS -DGOP_TEST \
  "$PWD/boards/avant-e/gop_axi_tb.sv" "$PWD/boards/avant-e/scaler_fifo_check.sv" \
  "$PWD/boards/avant-e/protocol_tb.cpp"

inputs=()
for picture in /tmp/avant-gop/*.hevc; do
  inputs+=("$picture" "${picture%.hevc}.obu")
done
/tmp/avant-gop-verilator/Vgop_axi_tb avant-gop-sim.obu "${inputs[@]}"
python3 boards/avant-e/demo.py verify-gop avant-gop-sim.obu
```

A directed AXI test verifies four-beat writes across a 4 KiB boundary, the final partial beat, backpressure, and commit after write responses.

```sh
codec=boards/agilex5/quartus/design/codec
verilator --binary --timing --assert -Wno-TIMESCALEMOD --top-module axi_write_boundary_tb \
  -I"$codec" --Mdir /tmp/avant-axi-write-boundary boards/avant-e/axi_write_boundary_tb.sv \
  "$codec/uhd_surface_axi.sv"
/tmp/avant-axi-write-boundary/Vaxi_write_boundary_tb
```

The pin-level echo test also exercises the archived bridge, bus turnaround and byte lanes with a stalled FIFO peer.

```sh
verilator --binary --timing -j 4 -Wno-TIMESCALEMOD --top-module phy_tb \
  --Mdir /tmp/avant-phy "$PWD/boards/avant-e/phy_tb.sv" \
  "$PWD/boards/avant-e/avant_transcodium.sv" "$PWD/boards/avant-e/avant_codec_protocol.sv" \
  "$REFERENCE/design/demos/ov5647/ft601_bridge.v"
/tmp/avant-phy/Vphy_tb
```

## FIFO protocol

The host sends either `ECHO` followed by a 32-bit test value, or `HEVC` followed by a 32-bit little-endian length from 1 to 65,535 and the access unit padded to a whole 32-bit word. Use one outstanding request. USB endpoint `0x02` carries requests. Endpoint `0x82` returns the echoed word or an 8,192-byte codec response.

The codec response contains up to 8,180 AV1 bytes, zero padding, and a 12-byte footer. The footer contains the ASCII signature `TCV1`, a little-endian status word, and a little-endian AV1 byte count. Status zero indicates success. Values below `0xe0` are codec status codes. Board status values are `0xe0` for an invalid request, `0xe1` for processing timeout, `0xe2` for a reference-picture access, `0xe3` for output overflow, and `0xe4` for a codec command on the echo build. A host that times out on a partial transaction must reset or reload the board before sending a new request.


The GOP image also accepts `DDR?` followed by a zero word, `GOP0` followed by an IDR length and padded payload, and `GOP+` followed by a continuation length and padded payload. `DDR?` returns a 32-bit little-endian status word with signature `0x4452` in the upper half and memory-ready in bit 0. `GOP0` clears the codec and reference session, preserving memory training. A completed picture commits the newly written surface after AXI writes retire. `0xe5` means LPDDR4 is unavailable. `0xe6` means a continuation arrived before a successful GOP picture.

On the instrumented image, `BURS` takes a little-endian argument of 0 or 1 to select one or four beats. It returns `0x42555200` with the selected mode in bit 0. The response footer retains its original layout. When the output is at most 8,156 bytes, offsets 8,156 through 8,179 contain `PRF1` and five little-endian counters in the CSV order. Longer outputs retain the full 8,180-byte payload capacity.

The natural-color image accepts up to 196,608 bytes per HEVC command and returns a 16,384-byte response with the same final 12-byte footer. Its maximum AV1 payload is 16,372 bytes. Status `0xe7` reports a natural decoder, surface or encoder failure.

The instrumented natural response uses the same six-word trailer in available padding. After `PRF1`, it reports input bytes and their CRC, replay bytes and decoder flags, 32-bit surface words written and the replay CRC, AXI write responses, and AXI read beats. The low 18 bits of the first two counter words hold byte counts. The input CRC occupies bits 27 through 18 of the first counter word. The replay word carries the packet phase in bits 20 through 18, followed by replay valid, decoder ready, result valid, supported and malformed in bits 25 through 21. The low 22 bits of the surface word hold its count, and bits 31 through 22 hold the replay CRC. Both CRCs start at zero and use the polynomial `0x233` with most-significant-bit-first input.
