# Sony AU0 parallel RTL staging

The stage instantiates eight copies of the exact retimed row decoder. Each lane takes the original prepacketized RBSP prefix and payload, with the original CABAC start, QP, and raster range held in the source receipt. The stage verifies all eight RBSPs against the unchanged Annex B access unit. Each lane takes a single start per picture and captures the active surface epoch at admission. Shared PPS matrices and chroma offsets latch with the picture lease. The row decoder retains the live transport's `slice_data_error` port.

The first lane owns macroblocks 0–3839. The other seven each own 4,080 consecutive macroblocks through macroblock 32,399. The wrapper tracks every lane's actual last accepted pixel, feeds the same per-lane pixel and terminal fields to the existing writer, and connects each lane's backpressure to its decoder. A successful lane terminal still requires the writer to see the assigned raster boundaries and positive decoder termination. A surface publishes after all eight lane writers retire. The shared DDR path locks AW and W to the same writer until both are accepted. It routes B using the writer ID and surface epoch. On an epoch change the existing fence suppresses publication and drains the older lease. The surrounding transport must finish or fault admitted source slices and drain memory before a new lease.

Strict Verilator lint passed across **52 HDL files**. The stage removes the single-instance trace-only bindings because eight instances would compete for the same trace filenames. The manifest records each removed trace hash and keeps the latest decoder datapath and original writer sources pinned. This stage accepts eight RBSP streams. The serial Annex B replayer proves original packet parsing and DDR publication on one lane; a concurrent Annex B distributor is outside this composition. [Parallel lint and resources](sony-au0-parallel-retimed-stage.json) · [Original serial Annex B and DDR proof](../../syntax/native_picture/chroma_first_level/sony-au0-first-level-live-annexb.json)

## Resource and traffic bounds

| Quantity | Source-derived bound |
| --- | ---: |
| CABAC and reconstruction instances | 8 |
| Shared DDR write ports | 1 |
| Write pairs per UHD I420 picture | 388,800 × 32 bytes |
| Shared arbiter grant clocks with both channels always ready | At least 777,600 |
| Aggregate writer B credits | At most 64 |
| Raw writer-band storage payload | 5,898,240 bits |
| Raw previous-pixel and syntax row storage payload | 625,920 bits |
| Raw base CABAC context-bank storage payload | 28,672 bits |
| Sum of these known storage arrays | 6,552,832 bits |
| Original compressed bytes per picture | 2,227,538 bytes |
| Minimum compressed input payload at 30 Hz | 66.826 MB/s |
| Minimum I420 DDR write payload at 30 Hz | 373.248 MB/s |
| Minimum compressed input payload at 32 Hz | 71.281 MB/s |
| Minimum I420 DDR write payload at 32 Hz | 398.131 MB/s |

The storage sum covers the listed arrays before other FIFOs, context mirrors, coefficient storage, control and device memory mapping. The external feeder interface can offer three bytes per clock on each lane. The writer grant lower bound excludes AW/W stalls, B service, arbitration conflicts with other FPGA clients, and publication latency. The measured independent VCL4 service left only 8,429 clocks against the 30 Hz slot at an assumed 125 MHz. Shared backpressure, source distribution, place-and-route timing and actual parallel cadence remain open. [Independent eight-slice service](../../syntax/native_picture/chroma_first_level/sony-au0-first-level-slice-service.json)

```sh
nice -n 17 python3 -B stage_au0_parallel_picture.py \
  "$NATIVE_AU0_ORACLE" "$NATIVE_AU0_WORK" "$FIRST_LEVEL_NATIVE" "$PARALLEL_AU0_STAGE" \
  --action lint --verilator "$VERILATOR"
```

## Concurrent replay harness

The concurrent harness uses the serial replay's exact source parser and shared DDR scoreboard. Each lane has its own RBSP cursor, admission, bit cursor and stock raster checker. The stalled schedule offsets lane starts and rotates input, coefficient and pixel acceptance phases. The scoreboard drives the DUT's shared AW/W/B interface with independent AW and W readiness, delayed per-writer B responses and inter-writer reply reordering. The picture clock starts at accepted lease, includes the real staggered starts and all writer waits, and stops only at the valid all-eight publication. A separate short probe admits one lane, injects a compressed-source error under an invalidated epoch, checks that neither the lane nor picture publishes success and requires a quiescence-gated reset before the complete picture.

```sh
ionice -c3 nice -n 17 python3 -B stage_au0_parallel_replay.py \
  "$NATIVE_AU0_WORK" "$PARALLEL_AU0_STAGE" "$PARALLEL_REPLAY" \
  --action check --verilator "$VERILATOR"
```

The preflight elaborates the real eight-instance RTL with assertions enabled and syntax-checks the C++ harness against its generated port header. It records generated-model size, compiler resource use during syntax checking, and source hashes. The prepared `obj/Vsony_au0_parallel_picture_tb.mk` builds the concurrent model with one worker. The verification script checks all eight original terminal records, the canceled partial-start probe, actual DDR bytes and the full stock I420 hash. [Replay preflight receipt](sony-au0-parallel-retimed-replay-preflight.json)

## Measured concurrent AU0

The stalled attached replay published the first Sony picture in **4,422,344 modeled clocks**, equivalent to **28.266 pictures/s** at an assumed 125 MHz. VCL5 was the last lane to reach its last pixel, at 4,407,889 clocks from its own admission. The final DDR response arrived at cycle 4,422,341, three clocks before the fence published. The replay exercised eight simultaneous decoders, 18 peak pending responses, and 61,851 responses reordered across writers. It matched all 32,400 macroblocks and 388,800 AW/W/B pairs. The actual accepted write bytes reproduced the independent stock I420 SHA-256 `6bd7694e672cec439ad4c80304536be7814c02dd959cd7dc4146b9592ec7a25b`. The bounded fault probe admitted lane 2 and advanced the epoch from 44 to 45. Its forwarded compressed-source error retired just lane bit 4, and the canceled incomplete picture did not publish. [Measured concurrent replay receipt](sony-au0-parallel-retimed-native.json)

The measured picture remained **255,678 clocks above 30 Hz** and **516,094 above 32 Hz** at an assumed 125 MHz. The isolated service result used a separate gap-3 schedule without the shared writer. The concurrent replay has its own independently phased source stalls and shared DDR backpressure. These numbers characterize the original AU0 picture in RTL simulation after prepacketized RBSP admission. The complete clip, simultaneous Annex B distribution, fitted clock and board throughput remain open.

```sh
ionice -c3 nice -n 17 /usr/bin/time -f 'maxrss_kib=%M elapsed_seconds=%e' \
  -o "$PARALLEL_REPLAY/build.resources" make -j1 -C "$PARALLEL_REPLAY/obj" -f Vsony_au0_parallel_picture_tb.mk
ionice -c3 nice -n 17 "$PARALLEL_REPLAY/obj/Vsony_au0_parallel_picture_tb" \
  "$NATIVE_AU0_WORK/private-picture-vectors.txt" "$NATIVE_AU0_ORACLE/stock.i420" "$ACTUAL_DDR_I420" 1 > "$PARALLEL_LOG"
python3 -B verify_au0_parallel_replay.py \
  "$PARALLEL_AU0_STAGE/sony-au0-parallel-retimed-stage.json" "$PARALLEL_REPLAY" \
  "$PARALLEL_LOG" "$ACTUAL_DDR_I420" "$PARALLEL_RECEIPT" --stalled
```

## Writer attribution

The attribution driver uses the same linked Verilator RTL archive and compiles one new host object against the generated debug interfaces. Its readers sample lane pixel offers before acceptance gating, writer band and chunk state, arbiter owner/grant state and per-writer B credits. A successful attribution run must reproduce the unchanged standalone replay transcript outside the added profile rows, including all original input, lane and picture cycles. The DDR result must match the same stock image.

The instrumented rerun reproduced the original transcript, stock I420 and **4,422,344-clock** publication. VCL5 saw **66,519** enabled pixel slots held by its writer, of which **66,231** fell during band flush and 288 during adapter emission. Across its 17 bands, VCL5 spent 300,139 clocks flushing, with 76,527 request clocks while the arbiter was unlocked and 50,955 while another writer owned it. Its owned AW/W stalls were 20,043 AW-only clocks, 13,803 W-only, and 2,651 with both blocked. The registered next-offer path hit its B-credit condition on 86,575 clocks, with at most eight pending responses. Multiplying the flush-hold slots by four gives 264,924 clocks on the fixture's four-phase output schedule, close to the 265,408-clock VCL5 service increase over isolated replay. Writer-state counters overlap and this comparison does not assign each added clock to a single DDR event. [Writer attribution receipt](sony-au0-parallel-writer-attribution.json)

On **119,782 of 388,800** completed AW/W pairs, another lane already had an outstanding request at completion. The smallest grant change would reuse the existing round-robin scan from the current owner plus one, exclude the current owner, and retain the lock with the newly registered owner when the pair completes. It would clear both split-beat flags for the new pair. With no different lane ready, the existing unlock and acquisition applies. The measured eligible edges count where this could remove a grant cycle in the existing trace. A new stalled whole-picture replay must measure the effect on fence latency. Same-lane retries and B-credit stalls remain separate.

```sh
ionice -c3 nice -n 17 python3 -B measure_parallel_writer_attribution.py \
  "$NATIVE_AU0_ORACLE" "$NATIVE_AU0_WORK" "$PARALLEL_REPLAY" "$WRITER_ATTRIBUTION" \
  --action replay --verilator "$VERILATOR"
```

## Retained cross-lane grant experiment

`replay_retained_writer_grant.py` stages a separate copy of the picture fence with the retained-grant change. It pins the original parallel model sources and copies the checked replay driver and include byte for byte. Assertions check that a partial pair keeps its owner, a completed pair with a ready different lane keeps the newly registered grant, and an empty scan releases the lock. The A/B uses the same stalled lane phases, shared DDR model, canceled-epoch probe, and final stock and fence checks.

```sh
ionice -c3 nice -n 17 python3 -B replay_retained_writer_grant.py \
  "$NATIVE_AU0_ORACLE" "$NATIVE_AU0_WORK" "$PARALLEL_AU0_STAGE" "$PARALLEL_REPLAY" "$RETAINED_GRANT_REPLAY" \
  --action replay --verilator "$VERILATOR"
```

The retained grant preserved all eight original terminals and all 388,800 AW/W/B pairs. The accepted DDR bytes matched stock and the canceled-epoch probe passed. Publication moved from 4,422,344 to **4,373,998 clocks**, saving **48,346** under the same stalled stimulus. VCL5 remained the slowest lane, with 4,359,481 service clocks and writer holds reduced from 66,519 to 54,417 enabled slots. Peak responses in flight rose from 18 to 31 and cross-writer B reorders rose from 61,851 to 85,880. Publication remained three clocks after the final B. At assumed 125 MHz the result is **28.578 modeled pictures/s**, **207,332 clocks** above the 30 Hz slot and **467,748 clocks** above 32 Hz. [Retained-grant A/B receipt](sony-au0-parallel-retained-writer-grant.json)

The next bounded writer cut uses two 16-row stores per lane. The next band can collect into a free store while the previous band drains using its own ordered raster descriptor. Once both stores hold work, existing pixel backpressure applies. Keep one active drain per lane, keep AW/W and B accounting unchanged, and recycle a store only after its final accepted B. Lease cancellation must drain accepted writes and suppress successful publication. Mirroring the eight existing stores requires another **5,898,240 raw payload bits** before port mapping and control. This changes the observed fill/flush serialization directly. The shared replay must measure the resulting service and any extra contention.

## Two writer bands with retained grants

`replay_ping_pong_writer.py` adds only the isolated-proven I420 store to the exact retained-grant deck. The combined source pin includes the store's isolated test receipt for full native B/P raster writes, bounded fault intake and same-instance retry. The retained-grant arbiter and the concurrent source/DDR driver remain the same bytes. The comparison uses the existing stalled schedule and the same original terminal, stock I420 and publication checks. It accepts zero decoder-to-writer holds when the new storage absorbs them. [Isolated two-band writer receipt](sony-i420-ping-pong-directed.json)

```sh
ionice -c3 nice -n 17 python3 -B replay_ping_pong_writer.py \
  "$NATIVE_AU0_ORACLE" "$NATIVE_AU0_WORK" "$PARALLEL_AU0_STAGE" "$PARALLEL_REPLAY" \
  sony-i420-ping-pong-directed.json "$COMBINED_WRITER_REPLAY" --action replay --verilator "$VERILATOR"
```

The combined replay published in **4,157,003 clocks**, saving **216,995** against retained grants alone and **265,341** against the original single-band writer. All eight lanes recorded zero writer-pixel holds under the same stalled input and DDR schedule. The last decoder terminal arrived at 4,142,484, the last B at 4,157,000, and publication followed three clocks later. All eight terminals and **388,800** AW/W/B pairs matched. The actual DDR capture reproduced the 12,441,600-byte stock I420 hash, and the canceled-epoch probe passed. The DDR model reached 32 pending B responses and 94,818 cross-writer response reorders. [Combined concurrent receipt](sony-au0-parallel-ping-pong-retained-grant.json)

At an assumed 125 MHz the measured service is **30.070 pictures/s** for this first concurrent AU0 picture. That leaves **9,663 clocks** below the 30 Hz budget, and **250,753 clocks** still to recover for 32 Hz. A clock of 124.710 MHz would meet 30 Hz for this measured cycle count. This is the shared-DDR RTL replay from prepacketized original RBSPs. Fitted timing, board throughput, continuous clip decoding, and downstream scaling and encoding remain open.

The staged two-band writer passed the exact B and P raster tests. It lowered stalled P-raster writer service from **3,454,846 to 2,469,755 clocks**. Every successful case wrote and retired **388,800** exact beats. The injected DDR fault allowed three second-band chunks to enter the local store while exactly eight first-band writes retired. The checker rejects a faulted DDR address outside that first band and the same instance passes its full retry. [Isolated writer receipt](sony-i420-ping-pong-directed.json)

```sh
python3 -B stage_i420_ping_pong.py "$PING_PONG_SOURCE"
nice -n 17 python3 -B ../replay_i420_store.py "$NATIVE_B_I420" "$NATIVE_P_I420" "$PING_PONG_TEST" \
  --writer "$PING_PONG_SOURCE/avc_uhd_i420_store.sv" --expect-prefetch --verilator "$VERILATOR"
```
