# P4 registered NV12 reader addresses

The fitted ProRes LT to HEVC control missed Bank A setup by 2.761 ns from the packed coding-unit reader's `band[3]` register to the DDR address buffer. The prototype registers each plane's band base and the running address in `nv12_coding_unit_reader_window_avc4`. It advances only when the address is accepted, then repeats the last visible luma and chroma rows for padding. A prepare cycle loads the first address for each coding-unit pair. [Routed control fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-native-fit.json)

Run both versions from the repository root with Python 3.11, Verilator, Make and a C++ compiler. Use a new directory for `WORK`. The runner resolves the control reader from the checked P4 source manifest and stages the prototype in the scratch directory. The test uses synthetic DDR responses, so it needs no camera media, licensed Intel IP, Quartus or board access.

```sh
python3 loadouts/hawkeye/tests/prores-lt-functional/p4-address/run.py "$WORK"
```

Use `--verilator /path/to/verilator` if the executable is outside `PATH`. Both packed models matched all 97,920 DDR addresses and 3,133,440 unpacked coded samples under backpressure. They preserved a stalled address through late `RLAST` and error `RRESP`, drained accepted reads, and completed the next picture. The prototype added 6,548 cycles in this test, about 32.7 µs at 200 MHz. The P4 control has additional failing paths in Bank A, PCIe, and codec logic. [Packed reader comparison](packed-comparison.json)

## Original-camera board-top replay and fit deck

Prepare the P4 control and oracles with the [native board-top commands](../README.md#native-board-top-model). Set `CONTROL` to the prepared P4 project and `MOUNTED_WORKSPACE` to the host root mounted at `/workspace` in the Quartus container. Stage `CANDIDATE` in that root and choose a fresh `REPLAY` directory. The staged fit uses two Quartus compile threads and the original board constraints.

```sh
tools=loadouts/hawkeye/tests/prores-lt-functional
python3 "$tools/qualify_timing_candidate.py" p4 stage "$CONTROL" "$CANDIDATE" "$MOUNTED_WORKSPACE"
python3 "$tools/qualify_timing_candidate.py" p4 replay "$CONTROL" "$CANDIDATE/model-project" \
  "$ORACLE" "$ORACLE" "$REPLAY" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
```

The board-top replay delivered 12 pictures from six original UHD packets repeated twice at **31.993 fps**, with **38.578 ms** maximum simulated host latency and zero 50 ms deadline misses. All encoded bytes and both stock decoder reconstructions matched the control. The replay confirmed the running-address registers in the elaborated packed-reader instance. [Packed board-top replay](packed-native-replay.json)

From the staged `fit-project` in the licensed Quartus 26.3 container, run `quartus_sh --flow compile hawkeye_prores_av1_fit -c hawkeye_prores_av1_fit`. Verify the active packed reader from the synthesis report, then check final TimeQuest setup and hold across all four corners. The [physical smoke](../README.md#three-second-native-dma-smoke) uses the exact image that passes routed timing and the named Bank A, PCIe, and codec checks.

```sh
python3 "$tools/qualify_timing_candidate.py" p4 verify-elaboration \
  "$CANDIDATE/fit-project" "$SYNTHESIS_PROOF"
```

The Quartus 26.3 synthesis report also confirms the active packed-reader instance and source. [Packed synthesis receipt](packed-active-synthesis.json)

The full active-reader fit improved Bank A setup from −2.761 ns to −1.190 ns. The worst Bank A path now starts at the C2H command FIFO and crosses the shared read-arbitration logic into the reader's prefetch state. PCIe setup was −0.336 ns and codec setup was −0.511 ns. The image remains pending timing closure before hardware testing. [Packed routed fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-packed-address-fit.json)

## Registered native DMA command paths

The C2H experiment captures each asynchronous FIFO descriptor in the memory clock domain, reserves capacity for all return beats, and holds a registered AR offer until the arbiter accepts it. Both versions passed the one- through eight-beat cases, with 20 addresses, 75 checked responses, stalled AR and R channels, five protocol faults, and reset recovery. The C2H-only board-top replay delivered 12 exact outputs at **31.994 fps** with **38.712 ms** maximum modeled latency and zero 50 ms deadline misses. The revised memory-side registers are present in the model and the C2H instance is present in Quartus synthesis. [C2H directed test](c2h-ar-comparison.json) [C2H board-top replay](c2h-ar-native-replay.json) [Model elaboration](c2h-ar-active-model.json) [Synthesis elaboration](c2h-ar-active-synthesis.json)

The H2C experiment uses the request size captured when PCIe accepts a read. It validates each subsequent completion against that size. Both versions passed 256-byte requests with full and split completions, a partially filled final DDR word, the existing lease and bounds checks, and fault cases. The 4,096-byte transfer took 5,965 cycles in both variants. [H2C directed test](h2c-issued-length-comparison.json)

Use the staged packed-address P4 candidate as `PACKED`. Choose fresh paths for the two directed test outputs, the combined candidate, and the board-top replay. Omit `--h2c-issued-length` to regenerate the separate C2H-only candidate.

```sh
python3 "$tools/p4-address/run_c2h_ar.py" "$PACKED/model-project" "$C2H_DIRECTED"
python3 "$tools/p4-address/run_h2c_issued_length.py" "$PACKED/model-project" "$H2C_DIRECTED"
python3 "$tools/p4-address/stage_c2h_ar.py" stage "$PACKED" "$TRANSPORT" --h2c-issued-length
python3 "$tools/qualify_timing_candidate.py" p4 replay "$CONTROL" "$TRANSPORT/model-project" \
  "$ORACLE" "$ORACLE" "$TRANSPORT/board-top-replay" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
python3 "$tools/p4-address/stage_c2h_ar.py" verify-model "$TRANSPORT" "$TRANSPORT_MODEL_PROOF"
python3 "$tools/p4-address/stage_c2h_ar.py" verify-synthesis "$TRANSPORT" "$TRANSPORT_SYNTHESIS_PROOF"
```

The routed DMA-command revision removed the former C2H FIFO-output path into the reader prefetch state. The registered AR offer into that state had +1.011 ns minimum setup slack across four corners. The H2C packet-half check reached +0.043 ns. The remaining worst global paths were the Bank A write ID RAM into the codec bridge B-channel FIFO at −1.450 ns, the writer backpressure into a vertical IDCT enable at −1.222 ns, and the PCIe C2H length into the read-state register at −0.361 ns. The named Bank A read address, read return, and C2H checks also missed setup. This routed image has no physical run. [DMA-command routed fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-dma-command-fit.json)

Use the [camera timing audit](../farm-campaign.md#prepare-the-exact-native-host) for the main fit verdict. Run the supplementary boundary report from the TRANSPORT fit directory with licensed Quartus 26.3. Use an absolute `AUDIT_DIR` pointing to this directory and a fresh `BOUNDARIES` output directory.

```sh
quartus_sta -t "$AUDIT_DIR/audit_changed_boundaries.tcl" hawkeye_prores_av1_fit dma "$BOUNDARIES"
```

## Codec writer ingress and Bank A write responses

The writer ingress buffers each scaler result before the fused NV12 row writer. Its registered queue occupancy drives the scaler's ready signal. Decode completion waits until the two queue stages drain. Both RTL variants wrote the same 97,200 DDR lines under independent AW and W stalls. The writer-ingress board-top model delivered 12 exact HEVC outputs at **31.994 fps** and **38.681 ms** maximum modeled latency. Both stock decoders matched the frozen output. [Writer directed test](writer-ingress-comparison.json) [Writer board-top replay](writer-ingress-native-replay.json)

The Bank A B-channel stage buffers the original AXI write ID and response status before the codec bridge FIFO. The arbiter's idle indication accounts for queued responses. Both RTL variants preserved codec and upload reply order and status under AW/W skew, codec backpressure, malformed response IDs, and reset. The new buffer held two replies and reopened its input after a consumer handshake. [Write-response test](registered-b-comparison.json)

The original-camera model with the B-channel stage matched all 12 HEVC outputs and both stock decoders at **31.994 fps**, with **38.681 ms** maximum modeled latency and zero 50 ms misses. Verilator elaborated the five buffer registers in the Bank A arbiter. [Write-response board-top replay](registered-b-native-replay.json) [Model elaboration](registered-b-active-model.json)

```sh
python3 "$tools/p4-address/run_writer_ingress.py" "$TRANSPORT/model-project" "$WRITER_DIRECTED" --verilator "$VERILATOR"
python3 "$tools/p4-address/stage_writer_ingress.py" stage "$TRANSPORT" "$WRITER"
python3 "$tools/p4-address/run_b_response.py" "$WRITER/model-project" "$B_DIRECTED" --verilator "$VERILATOR"
python3 "$tools/p4-address/stage_b_response.py" stage "$WRITER" "$REGISTERED_B"
python3 "$tools/qualify_timing_candidate.py" p4 replay "$CONTROL" "$REGISTERED_B/model-project" \
  "$ORACLE" "$ORACLE" "$REGISTERED_B/board-top-replay" --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
python3 "$tools/p4-address/stage_b_response.py" verify-model "$REGISTERED_B" "$B_MODEL_PROOF"
```

## Historical scalar-reader experiment

Use `run.py --scalar` to reproduce the isolated scalar-reader prototype. The historical whole-board experiment staged that scalar source while the P4 route elaborated the original packed reader. Its **31.994 fps**, **38.578 ms** maximum modeled latency, and exact output hashes describe the baseline packed path. Its routed image repeated the baseline Bank A, PCIe, and codec setup failures. [Scalar comparison](comparison.json) [Historical replay](native-replay.json) [Historical fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-registered-address-fit.json)

## C2H core range admission

The 2698 routed fit reported −0.361 ns from the held lease length through two carry chains into the PCIe read state. The candidate converts host span and address capacity into aligned payload budgets before comparing the original length. The host span reserves four marker bytes. A 32-byte-aligned host base leaves room for those bytes in its final aligned marker slot. The transfer length, posted marker address, state sequence and watchdog behavior use the existing implementation.

The budget formulas matched the original over 4,200,378 boundary and sampled combinations. Both RTL variants completed the existing posted-write byte and lease checks, including odd payload tails and error quarantine. The directed comparison also rejects a span smaller than the marker and overflow at the last aligned host address. [Range admission comparison](c2h-range-comparison.json)

```sh
python3 "$tools/p4-address/test_c2h_range.py" "$DIRECTED" --verilator "$VERILATOR"
python3 "$tools/p4-address/stage_c2h_range.py" "$P4_CONTROL_VARIANT" "$RANGE_CANDIDATE"
```

The combined writer ingress, Bank A write-response, and C2H range candidate matched 12 native board-top model outputs from six original pictures. It measured 31.994 modeled fps and 38.681 ms maximum latency with zero 50 ms misses. The capture and both independent decoder outputs match the write-response-only revision. The full fit uses the same clock constraints as the earlier registered DMA image. [Combined native replay](b-response-c2h-range-native-replay.json)

## Bank A upload issue

The 6994 routed fit missed Bank A setup by 1.165 ns at the slow 100 °C corner. Its ten worst Bank A paths all start at the same EMIF read-response ID bit, cross write quarantine and the upload AW/W handshake, and end at upload FIFO RAM read addresses. Each has nine logic levels and 4.766 ns of routing delay. The PCIe link still misses setup by 0.311 ns and the codec clock has 0.072 ns setup slack. [Routed fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-b-response-c2h-range-fit.json)

The candidate adds a two-entry issue buffer in the DDR clock domain. Registered local capacity advances the asynchronous FIFO read pointer, and each write command stays in the issue buffer until both AW and W retire. The arbiter still quarantines new writes on the cycle it sees a malformed response. Both RTL variants completed 31 ordered writes and responses under independent AW and W stalls. The candidate accepted two additional FIFO entries under backpressure. Both variants allowed a locked AW to complete W through quarantine and completed five fresh writes after reset. [Directed comparison](upload-issue-comparison.json)

The 45b9 board-top model delivered 12 exact HEVC outputs from six original UHD camera pictures at **31.978 modeled fps**, with **38.846 ms** maximum latency and zero 50 ms misses. The HEVC bytes and the FFmpeg and libde265 decoded-frame hashes matched 6994. The model elaborated all five Bank A issue registers. The candidate is ready for fitting and the timing audit. [Native camera replay](upload-issue-native-replay.json) [Model elaboration](upload-issue-active-model.json)

Use the staged 6994 candidate as `RANGE_CANDIDATE`. The following builds the candidate and runs the native camera replay using one compile worker.

```sh
python3 "$tools/p4-address/stage_upload_issue.py" compare "$RANGE_CANDIDATE/model-project" \
  "$UPLOAD_DIRECTED" --verilator "$VERILATOR"
python3 "$tools/p4-address/stage_upload_issue.py" stage "$RANGE_CANDIDATE" "$UPLOAD_CANDIDATE"
python3 "$tools/qualify_timing_candidate.py" p4 replay "$CONTROL" "$UPLOAD_CANDIDATE/model-project" \
  "$ORACLE" "$ORACLE" "$UPLOAD_CANDIDATE/board-top-replay" --jobs 1 --verilator "$VERILATOR" \
  --ffmpeg "$FFMPEG" --dec265 "$DEC265"
python3 "$tools/p4-address/stage_upload_issue.py" verify-model "$UPLOAD_CANDIDATE" "$UPLOAD_MODEL_PROOF"
```

From the respective fit directories, run the supplementary boundary report for the original and candidate builds. It checks the original arc in the control, then checks that the candidate removed it and that both paths through the issue buffer bind across all four setup and hold corners. The standard whole-design audit still gates programming.

```sh
quartus_sta -t "$AUDIT_DIR/audit_changed_boundaries.tcl" hawkeye_prores_av1_fit upload-control "$CONTROL_BOUNDARIES"
quartus_sta -t "$AUDIT_DIR/audit_changed_boundaries.tcl" hawkeye_prores_av1_fit upload-issue "$UPLOAD_BOUNDARIES"
```

## Bank A read-token decode

The 6994 named paths from the EMIF read ID missed setup by 0.358 ns at the address buffer, 0.622 ns at the codec return buffer, and 1.106 ns at C2H burst accounting. All three traversed the RID-selected burst counter mux and zero reduction. The candidate stores the expected RLAST bit for each owner's active token. Each owner checks its ID and expected RLAST in parallel. The original same-cycle quarantine still blocks new grants on malformed responses, and existing locked AW/W or AR offers can finish. [6994 named paths](read-token-6994-timing.json)

The exact 45b9 control and candidate matched every interface cycle at read depths 1, 3, and 16. The depth-16 replay covered 107 read addresses and 482 response beats. The tests include full-queue replacement on the same edge as retirement, wrapped pointers, both owners, stalled R, a 256-beat burst, four protocol fault cases, locked AR completion, and reset. The dual-clock H2C write regression also passed all 31 writes and status returns, with both AW/W orders and immediate fault isolation. [Directed comparison](read-token-comparison.json)

The `c4d2` board-top replay matched the 45b9 encoded stream, both independent decoder hashes, and all release and completion timestamps. It produced 12 outputs from six original Blackmagic pictures at **31.978 modeled fps**, with **38.846 ms** maximum latency and zero 50 ms misses. The generated Verilator model contains both Bank A expectation bits. [Native camera replay](read-token-native-replay.json) [Model elaboration](read-token-active-model.json)

The 60-picture `c4d2` run used 60 distinct original Blackmagic packets. It matched the `6994` HEVC bytes and both decoded-plane hashes at **32.006 modeled fps**, with **38.900 ms** maximum latency and zero 50 ms misses. The 600-second host bundle uses this exact candidate's runtime base for 19,200 releases. Its firmware hash matches the earlier fixture. [60-picture replay](read-token-sixty-native-replay.json) [Host preparation](../README.md#sixty-distinct-hevc-pictures)

```sh
python3 "$tools/p4-address/stage_read_token.py" compare "$UPLOAD_CANDIDATE/model-project" \
  "$READ_TOKEN_DIRECTED" --verilator "$VERILATOR"
python3 "$tools/p4-address/stage_read_token.py" stage "$UPLOAD_CANDIDATE" "$READ_TOKEN_CANDIDATE"
python3 "$tools/qualify_timing_candidate.py" p4 replay "$CONTROL" "$READ_TOKEN_CANDIDATE/model-project" \
  "$ORACLE" "$ORACLE" "$READ_TOKEN_CANDIDATE/board-top-replay" --jobs 1 --verilator "$VERILATOR" \
  --ffmpeg "$FFMPEG" --dec265 "$DEC265"
python3 "$tools/p4-address/stage_read_token.py" verify-model "$READ_TOKEN_CANDIDATE" "$READ_TOKEN_MODEL_PROOF"
```

The supplementary four-corner audit reports the original EMIF RID paths to all three endpoint families in both decks. It also checks both registered owner expectations to the address buffer, each owner expectation to its return path, and the paths that advance the expectations. Run it from each fit directory and compare the resulting slacks alongside the standard whole-design timing audit.

```sh
quartus_sta -t "$AUDIT_DIR/audit_changed_boundaries.tcl" hawkeye_prores_av1_fit read-token-control "$READ_TOKEN_CONTROL_PATHS"
quartus_sta -t "$AUDIT_DIR/audit_changed_boundaries.tcl" hawkeye_prores_av1_fit read-token "$READ_TOKEN_PATHS"
```

## PCIe capture placement and decoder request enable

The 45b9 final PCIe report lists seven failing zero-logic routes from the hard HIP to `payload_dma|rx_sample_tlp[141]`, `[158]`, `[178]`, `[184]`, `[189]`, `[247]`, and `[248]`. The fit-only sibling applies periphery-to-core placement and routing optimization to these captures. The archived panel also records two error captures whose routes pass through a logic level. The new placement has separate fit hashes and uses the same `c4d2` runtime base, model inputs, firmware, and host sources. [Exact 45b9 PCIe paths](hip-capture-45b9-timing.json)

```sh
python3 "$tools/p4-address/stage_hip_capture.py" "$READ_TOKEN_CANDIDATE" "$HIP_CANDIDATE"
```

The 45b9 codec setup miss was 0.489 ns through the reset, writer and cache ready gates into worker 1's held-request payload enable. The worker change samples the source tag, byte count, and offset while the hold slot is available. The existing hold flag still controls when the saved payload can drive the interface. The dedicated comparison used the first original Blackmagic packet with the exact decoder source. It matched 29,390 cycles, including 1,800 reads, parser and payload stalls, 20,599 pixel beats, and reset during a held request. [45b9 routed fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-upload-issue-fit.json) [Worker request comparison](worker-request-comparison.json)

The combined `97bf` board-top replay matched the `c4d2` HEVC capture, both decoded-plane hashes, and every release and completion timestamp. It delivered 12 outputs from six original Blackmagic pictures at **31.978 modeled fps**, with **38.846 ms** maximum latency and zero 50 ms misses. The matching three-second host bundle uses this runtime base for 96 releases. [12-output replay](worker-request-native-replay.json)

The 60-picture `97bf` board-top run also matched `c4d2` at every release and completion timestamp. It delivered **32.006 modeled fps**, with **38.900 ms** maximum latency and zero 50 ms misses. The HEVC capture and both stock decoders matched the 60-picture oracle. The verified 600-second host source bundle binds the `97bf` base and uses the original firmware bytes for 19,200 releases. [60-picture replay](worker-request-sixty-native-replay.json) [Host preparation](../README.md#sixty-distinct-hevc-pictures)

```sh
python3 "$tools/p4-address/stage_worker_request.py" compare "$READ_TOKEN_CANDIDATE/model-project" \
  "$WORKER_DIRECTED" --packet "$FIXTURE_60/frame-0.prores" --verilator "$VERILATOR"
python3 "$tools/p4-address/stage_worker_request.py" stage "$HIP_CANDIDATE" "$WORKER_CANDIDATE"
```

The combined worker and PCIe image uses a new runtime base. Use its own replay receipt and the checked camera fixture to prepare the matching host. The four-corner audit checks the original codec reset path and the replacement capture paths from both the parser and decoder payload logic, plus the local hold enable. Run the [whole-design audit](../farm-campaign.md#prepare-the-exact-native-host) before programming.

```sh
quartus_sta -t "$AUDIT_DIR/audit_changed_boundaries.tcl" hawkeye_prores_av1_fit worker-request-control "$WORKER_CONTROL_PATHS"
quartus_sta -t "$AUDIT_DIR/audit_changed_boundaries.tcl" hawkeye_prores_av1_fit worker-request "$WORKER_REQUEST_PATHS"
```

The 97bf fit routed on HawkEye’s Arria 10 GX 480. Bank A setup misses by 0.858 ns at the write readback comparison. Codec setup misses by 0.384 ns at the ProRes LEVEL codebook. PCIe setup misses by 0.317 ns from requester ownership through transmit arbitration to the BAR completion data enable. The named Bank A read-return path misses by 0.089 ns. All global hold checks passed. The timing results keep this image outside the physical campaign. [97bf routed timing](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-worker-request-fit.json)

## Write verification and completion capture

The `4b874c0e` candidate captures Bank A write-verification operands with their tag before comparing masked bytes. It preserves all eight consecutive verification beats and delays the first B response by one cycle for the 256-bit Bank A path. The 512-bit traces matched cycle for cycle. The base read response FIFO uses its vacancy to capture the payload, while the original push predicate still controls occupancy. Three queue depths matched the valid output and response control under backpressure and protocol faults. [Write verification comparison](verify-compare-comparison.json) · [Read return comparison](base-return-capture-comparison.json)

The ProRes decoder uses the shared short-prefix LEVEL classifier. The test compares 819,193 accepted-width codewords and 145 streamed cases with valid and malformed input. The PCIe change captures read data in the spare slot before the existing acceptance gate publishes it. The completion comparison verifies stalled transmit, same-edge replacement, rejected arrivals, posted BAR writes, reset and link interruption. [ProRes LEVEL comparison](level-compare-comparison.json) · [BAR completion comparison](completion-capture-comparison.json)

Use the exact `97bf` deck as `WORKER_CANDIDATE` and fresh paths for each result. Then use the [sixty-picture recipe](../README.md#sixty-distinct-hevc-pictures) to qualify the combined candidate.

```sh
p4="$tools/p4-address"
python3 "$p4/stage_verify_compare.py" compare "$WORKER_CANDIDATE/model-project" "$VERIFY_RESULT" --verilator "$VERILATOR"
python3 "$p4/test_level_compare.py" "$WORKER_CANDIDATE/model-project" "$LEVEL_RESULT" --verilator "$VERILATOR"
python3 "$p4/test_completion_capture.py" "$WORKER_CANDIDATE/model-project" "$COMPLETION_RESULT" --verilator "$VERILATOR"
python3 "$p4/test_base_return_capture.py" "$WORKER_CANDIDATE/model-project" "$READ_RESULT" --verilator "$VERILATOR"
python3 "$p4/stage_verify_compare.py" stage "$WORKER_CANDIDATE" "$NEXT_CANDIDATE" --complete
```

The combined `4b874c0e` board-top replay matched the exact HEVC stream from the previous RTL revision on 60 distinct, unchanged Blackmagic ProRes packets. Both decoders matched every visible sample. At 32 Hz release, the replay measured 32.004 modeled fps, 39.221 ms maximum release-to-host and zero 50 ms misses. The maximum increased by 0.320 ms after the verification and capture changes. [Combined sixty-picture replay](capture-sixty-native-replay.json)

The exact `4b874c0e` image routed at 70,623 ALMs, 226 M20Ks and 128 DSPs. The four-corner audit found +0.216 ns minimum codec setup, +0.015 ns global hold and positive slack in all six named Bank A, codec and DMA groups. Global setup still misses Bank A by 0.625 ns through the duplicate write address comparison into the codec source write FIFO address. PCIe misses by 0.323 ns from the hard IP RX error bit into the application's reduction register. The supplemental operand capture report found no fitted registers for its first selector. The whole-design and six named audits completed. The negative setup verdict keeps this image outside the board campaign. [Routed timing](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-verification-capture-fit.json) [Six named groups](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-verification-capture-named.json)

## Bank A write admission and PCIe capture placement

The next candidate registers the duplicate address comparison in 16-bit groups and retires the combined result on the existing write handshake. The comparison uses the bridge from the timing-passing diagnostic P1 image as a source-matched donor. The P4 test covers both 256-bit and 512-bit data widths, with sequential and interleaved writes. All four checks preserved ordered read and write responses, including a parked duplicate address with late data. The final native read to first write response still takes five cycles at 256 bits and four at 512 bits. [Write admission comparison](write-admission-comparison.json)

The integrated candidate also moves the C2H payload gather into one-hot fill slots and applies fitted receive error, receive data and transmit ready capture sites from the earlier routed images. Reuse the whole-design and named audits to check the new paths on the resulting image.

```sh
python3 "$p4/stage_write_admission.py" compare "$NEXT_CANDIDATE" "$P1_DONOR_BRIDGE" \
  "$ADMISSION_DIRECTED" --verilator "$VERILATOR"
python3 "$p4/stage_write_admission.py" stage "$NEXT_CANDIDATE" "$P1_DONOR_BRIDGE" \
  "$ADMISSION_CANDIDATE" "$ADMISSION_DIRECTED/result.json"
```

The combined 60-picture model matched the previous HEVC stream byte-for-byte at the same 32 Hz release times and both independent decoders agreed. The model delivered 31.996 fps with 40.301 ms worst release-to-host and zero 50 ms misses. The worst release-to-host time rose by 1.080 ms. The 600-second driver built against the farm kernel. Routed closure and physical replay remain open. [60-picture replay](write-admission-sixty-native-replay.json) [Farm driver](write-admission-farm-600.json)

## Bank A response and PCIe data timing

The exact `921fde48` image assembled at 71,078 ALMs, 219 M20Ks and 128 DSPs. Codec setup reached +0.163 ns and global hold reached +0.015 ns. Setup still missed by 0.635 ns in Bank A and 0.601 ns in the PCIe core. The named H2C packet-half group missed by 0.086 ns. TimeQuest traced the misses through the return-to-FIFO control, the packed reader's pixel address selection, and requester-ID qualification of PCIe data and packet accounting. [Four-corner timing](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-write-admission-fit.json) [Exact endpoints](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-write-admission-endpoints.json) [Named groups](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-write-admission-named.json)

The `4ee8f66f` successor registers the Bank A write returns and pixel stream before their asynchronous queues. The PCIe receiver keeps live owner validation at the state and issue boundary while separating private payload capture and packet-half updates. The transmitter samples data independently of the qualified issue. Its directed replay checks five exact posted beats, six blocked cycles, packet-owner retention after a split-beat pause, legacy priority, and the HIP ready latency. A long HIP sample placement is released so Quartus can place it against both the input and downstream completion memory. [Directed TX timing cut](response-cut-tx-result.json)

```sh
python3 "$tests/p4-address/stage_response_cut.py" "$P4_WRITE_ADMISSION" "$P4_RESPONSE_CUT"
python3 "$tests/qualify_timing_candidate.py" p4 replay "$P4_CONTROL" "$P4_RESPONSE_CUT/model-project" \
  "$PACKETS_60" "$ORACLE_60" "$FRESH_MODEL" --sixty --jobs 1 \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
```

The exact C6 model matched all 60 unchanged camera inputs and both stock
decoders at 31.996 fps, with 40.300 ms maximum latency and zero misses. The farm
built the exact three- and 600-second modules. The latter firmware passed all
19,200 scheduler releases and rejected all nine injected faults.
[60-picture replay](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-response-cut-sixty.json)
[600-second module](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-response-cut-farm-600.json)
[600-second scheduler checks](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-response-cut-scheduler.json)

C7 computes the partial final-slot mask when the PCIe read address retires.
Both burst modes matched every posted byte and control cycle for all lengths
from one to 544 bytes, with malformed-response and owner-loss quarantine.
The codec writer now captures each bank's absolute line address and the
one-hot slot when it accepts a token. The paired run matched every cycle and
all 3,110,400 NV12 bytes, including seven directed fault cases.
[C2H replay](burst-tail-directed.json) [Codec row-slot replay](row-slot-directed.json)

```sh
p4="$tests/p4-address"
python3 "$p4/stage_burst_tail.py" compare "$P4_RESPONSE_CUT/model-project" "$TAIL_TEST" --verilator "$VERILATOR"
python3 "$p4/stage_burst_tail.py" stage "$P4_RESPONSE_CUT" "$P4_PAYLOAD_ROW_CUT" "$TAIL_TEST/result.json" \
  --row-receipt "$p4/row-slot-directed.json"
```

## C2H host acknowledgment timing

C8 retains the host ACK transition into the outer `RELEASE` state. The child
download engine retires its completion from registered `RELEASE` one cycle
later. BAR status and the external lease release keep their original timing.
[Directed C7-to-C8 comparison](c7-release-directed.json)

Run the optional C8 audit from the fitted project directory. It measures both
reported RX inputs to each outer ACK state and the registered release to the
child FSM, including a separate check of its former worst `IDLE` endpoint.
`nodes.tsv` records every exact routed register name and any fitter
duplicate suffix. `paths.tsv` records the worst setup and hold path across all
matched copies for each group at each of the four corners. Missing registers,
paths or corners fail the audit. Use the whole-design audit for admission.

```sh
quartus_sta -t "$p4/audit_c8_release.tcl" hawkeye_prores_av1_fit "$C8_RELEASE_TIMING"
```

The exact C8 fit passed all six original named groups and all six new ACK groups at four corners. Global setup still missed by 0.253 ns from the PCIe HIP to `link_up_sync`, by 0.087 ns from the Bank A reset anchor to the native command queue head, and by 0.054 ns from the ProRes entropy reservoir to the RUN table. The fit used 71,921 ALMs, 219 M20Ks and 128 DSPs. The full 135-picture board-top model matched the C7 packet hash and both decoder hashes, preserved the source PTS and DTS, and delivered 31.987 modeled fps with 41.055 ms worst release-to-host. Mean VMAF was 98.802 and p05 was 98.129. Hardware admission remains open. [Routed C8 audit](c8-routed-audit.json) [Full C8 replay](c8-fullclip-native-replay.json)

## PCM readout comparison with SCU200

SCU200 `a6af712` overlaps the next 32-bit BRAM word request with PCM byte output and sweeps DDR result-read sizes independently of write bursts. The HawkEye C8 source already uses an outstanding read window ahead of PCM input. Its paired reader fetches 24 lines before emitting each pair and can have eight accepted row reads queued. The native C2H path gathers one burst of up to eight 32-byte beats across the clock bridge before it posts the result. The full C8 replay issued 1,661,175 of these DDR read requests over 135 pictures. [SCU200 PCM design and measurements](https://github.com/AEW2015/Transcodium/blob/a6af712014a671fffd49f00c1b8b8ab4688f54fa/docs/scu200-hardware-demo-plan.md#L67-L114)

The full C8 board-top model spent a median 6.066 ms from H2C start to upload fence, 26.741 ms from codec submission to output fence, and 6.524 ms from output fence to host acknowledgment. Summed per-stage service times give 274.737 MB/s H2C and 482.910 MB/s payload delivery, with modeled PCIe and DDR. The isolated read sweep submits the first exact 3,149,860-byte HEVC packet using the C8 C2H engine and its asynchronous bridge at 250 MHz PCIe and 200 MHz DDR clocks. The codec and packet write stages are outside that measurement. [C8 phase timing and download sweep](c8-c2h-width-model.json)

| Result burst | DDR reads per packet | Drain with 8-cycle memory response | Drain with 24-cycle memory response |
| ---: | ---: | ---: | ---: |
| 4 beats | 24,609 | 3.568 ms, 882.7 MB/s | 5.537 ms, 568.9 MB/s |
| 8 beats | 12,305 | 2.461 ms, 1,280.0 MB/s | 3.445 ms, 914.2 MB/s |
| 16 beats | 6,153 | 1.846 ms, 1,706.6 MB/s | 2.338 ms, 1,347.3 MB/s |

Every isolated variant returned 98,434 beats and every payload byte. The test checked both 4 KiB address boundaries, short tails, posted-byte masks, TX backpressure, the result fence and terminal marker, ACK retirement, malformed RLAST and link-owner loss. The 16-beat candidate keeps the same external writes and one outstanding burst.

The joined board-top replay submitted six original UHD ProRes LT packets twice and matched every HEVC access unit and both stock decoder hashes. Increasing the result burst to sixteen beats reduced DDR reads from 147,660 to 73,836, with 1,181,208 beats transferred in both cases. Median result fence to host acknowledgment fell from 6.523 ms to 4.285 ms, or 483.1 to 737.3 MB/s. Worst release-to-host fell from 40.179 ms to 37.996 ms, with zero 50 ms misses in both runs. These measurements use modeled PCIe and DDR. [Joined width comparison](c8-c2h-16-joined-replay.json)

The separate packed-reader sweep matched all 97,920 row reads and 3,133,440 coded samples, including malformed RLAST, failed RRESP, and recovery. Increasing eight to sixteen outstanding rows saved 0.139 ms at the 8-cycle response and 0.593 ms at the 24-cycle response. Maximum read debt grew from eight to thirteen and sixteen respectively. Retain the existing eight-row window until a shared-memory test shows a benefit from spending those extra arbiter credits. [Packed PCM window sweep](c8-pcm-row-window-model.json)

```sh
python3 "$p4/test_c2h_burst_width.py" compare "$C8/model-project" "$FULL_P4_FIXTURE" \
  "$FULL_C8_MODEL" "$C2H_SWEEP" --verilator "$VERILATOR"
python3 "$p4/test_c2h_burst_width.py" stage "$C8" "$C2H_SWEEP/result.json" "$C8_C2H_16"
python3 "$tests/qualify_timing_candidate.py" p4 replay "$CONTROL" "$C8_C2H_16/model-project" \
  "$SEALED_BLACKMAGIC_SIX" "$SEALED_BLACKMAGIC_SIX" "$C8_C2H_16_JOINED" \
  --jobs 1 --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
python3 "$p4/test_c2h_burst_width.py" compare-joined "$C8_JOINED" "$C8_C2H_16_JOINED" "$JOINED_WIDTH_RECEIPT"
python3 "$p4/test_pcm_read_window.py" "$C8/model-project" "$PCM_WINDOW_SWEEP" --verilator "$VERILATOR"
```

## Bank A native command data capture

The C8 Bank A setup miss goes through `a_memory_ready` and the push enable into the 321-bit native command head. The separate timing candidate samples the data for a free parity bank locally, with the original push and pop conditions controlling occupancy, ordering and visibility. Its directed test preserved every valid transfer and ready/valid edge over 4,077 cycles. It checked 1,528 retired commands, 582 simultaneous pushes and pops, upstream and downstream stalls, and 23 nonempty resets. It retains the eight-beat result path. After fitting, check the Bank A command-bank write enables and the new output data mux separately. [Cycle-exact native command comparison](c8-native-command-capture-directed.json)

```sh
python3 "$p4/stage_native_command_capture.py" compare "$C8/model-project" "$COMMAND_CAPTURE" --verilator "$VERILATOR"
python3 "$p4/stage_native_command_capture.py" stage "$C8" "$COMMAND_CAPTURE/result.json" "$C8_COMMAND_CAPTURE"
```

## ProRes RUN book timing

The C8 worker 0 setup miss goes from reservoir bit 53 through symbol reconstruction to the next RUN book. The P1 `b665` implementation already used the same ProRes decoder source. Its RUN update selects the next book directly from the leading nine bits and preserves the wide malformed-code behavior. On exact C8 inputs, the test repeated 884,730 normal and 262,144 wide codeword checks, plus 145 streamed vectors with 555 matching coefficient events over 2,961 cycles. Updates and retirement stay in their original cycles. Use the two-worker four-corner RUN audit on fitted P4. [C8 RUN differential](c8-run-order-directed.json) [P1 routed reference](../p1-readback/README.md#run-book-prefix-decode)

```sh
python3 "$p4/stage_c8_run_order.py" compare "$C8/model-project" "$C8_RUN_COMPARE" --verilator "$VERILATOR"
python3 "$p4/stage_c8_run_order.py" stage "$C8" "$C8_RUN_COMPARE/result.json" "$C8_RUN_ORDER"
quartus_sta -t "$tests/p1-readback/audit_run_prefix.tcl" hawkeye_prores_av1_fit "$C8_RUN_TIMING"
```

## PCIe HIP capture placement

The HIP `dl_up` signal reaches the canonical and duplicated fabric link registers with zero logic levels. Their setup slacks are −0.242 ns and −0.253 ns. The RX error violation is −0.104 ns through the generated HIP wrapper's single error reduction. The candidate requests periphery-to-core placement and routing optimization on both logical captures. Fitter register locations, duplicates, and resulting setup and hold slack still need measurement. The capture audit reports each fitted copy at all four corners. The separate core-side scatter page counter path also needs whole-design timing review. [HIP stage receipt and exact observed sites](c8-hip-captures-staged.json)

```sh
python3 "$p4/stage_c8_hip_captures.py" "$C8" "$C8_HIP_CAPTURES"
quartus_sta -t "$p4/audit_c8_hip_captures.tcl" hawkeye_prores_av1_fit "$C8_HIP_TIMING"
```

## Combined C8 successor

The stager rebuilds the four checked changes from the exact C8 predecessor. It rejects overlapping RTL edits and binds the five modified source files, the fit QSF, and each component receipt to the new base ID. The fit QSF carries the HIP capture assignments. The paired model uses the existing QSF and exercises the C2H width, Bank A capture, and ProRes RUN changes. [Combined source receipt](c8-successor-staged.json)

The model for `3fbc067a` submitted the six original UHD ProRes LT packets once. It matched the six ordered HEVC access units and both stock decoder hashes, delivered **31.819 modeled fps**, and reached a maximum release-to-host latency of **37.807 ms** with zero 50 ms misses. The model issued 36,918 result DDR reads for all 590,604 transferred beats. [Six-picture replay](c8-successor-six-replay.json)

The full original clip passed on the same model with all 135 packet hashes and original PTS and DTS verified. It delivered **31.988 modeled fps** with **38.886 ms** worst release-to-host latency and zero 50 ms misses. Both stock decoders matched the independent scaled reference. Mean VMAF was **98.802**, p05 was **98.129**, and the HEVC I_PCM playback rate was **755.211 Mb/s**. The sixteen-beat result path used 830,655 reads for 13,288,590 beats. [Full-clip successor replay](c8-successor-fullclip-native-replay.json)

```sh
python3 "$p4/stage_c8_successor.py" "$C8" "$C8_SUCCESSOR"
python3 "$tests/qualify_timing_candidate.py" p4 replay "$CONTROL" "$C8_SUCCESSOR/model-project" \
  "$SEALED_BLACKMAGIC_SIX" "$SEALED_BLACKMAGIC_SIX" "$C8_SUCCESSOR_MODEL" --single-pass-six \
  --jobs 1 --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
```

The mounted fit bundle verifies both source decks and the nine external assets before admission to the shared Quartus guard. The guarded run compiles the exact fit QSF and records global timing and the six original P4 named groups. It also checks each fitted HIP capture, both ProRes RUN paths, and the six C2H acknowledgment groups at all four corners. Timing admission requires nonnegative setup and hold for every added group and a pass from the global and original named audits.

```sh
bash "$P4_FIT_BUNDLE/run.sh" --preflight
bash "$P4_FIT_BUNDLE/run.sh" --run
```

The fitted `3fbc067a` image uses 72,978 ALMs, 112,709 registers, 219 M20Ks, and 128 DSPs. Every original named path and each supplemental HIP capture, RUN book, and ACK group passed. Global hold is +0.016 ns. Global setup misses are −0.343 ns from the fabric link register to the C2H host-base command registers, −0.113 ns from the Bank A reset anchor to the HMC tile register, and −0.046 ns from the packed PCM sample index to the Bank A pixel stage. Hardware admission remains open. [Exact routed receipt](c8-successor-routed-fit.json)

The direct HIP capture minima are +0.550 ns for link and +0.132 ns for RX error. The whole hard HIP clock pair still has −0.073 ns setup and +0.545 ns hold across 441 timed paths. The timing-positive `b665` donor had +0.063 ns setup and +0.469 ns hold across 423 timed paths. Its fixed link capture at `FF_X14_Y21_N32` had +0.146 ns worst direct setup. The P4 link capture routed at `FF_X19_Y45_N2`. The supplemental HIP audit now exports every negative clock-pair endpoint and separate worst-path summaries at four corners. The earlier aggregate result gives only the worst slack for the pair. [Donor timing](../../../../../benchmarks/hawkeye/blackmagic-lt-p1-run-prefix-fit.json)

The PCM reader follow-up registers the row and per-lane byte selectors as it accepts the previous sample. It uses the existing packed sample rhythm and keeps the selection stable under backpressure. The directed model matched all 3,133,440 coded samples, 97,920 reads, both fault cases, and the original cycle counts at 8- and 24-cycle DDR response latencies. [Selector comparison](c8-successor-sample-select-directed.json)

The PHY reset follow-up places the generated fabric launch register at the exact `b665` donor site `FF_X31_Y45_N56`. The donor and successor use the same Bank A EMIF QIP and HMC capture site `TILECTRL_X78_Y114_N2`. That donor path had +0.366 ns setup, and the P4 source had routed at `FF_X33_Y71_N38`. The fit-only assignment needs its own placement binding and four-corner timing check. [PHY placement receipt](c8-successor-bank-a-phy-placement.json)

```sh
python3 "$p4/stage_pcm_sample_select.py" compare "$C8_SUCCESSOR/model-project" \
  "$PCM_SAMPLE_COMPARE" --verilator "$VERILATOR"
python3 "$p4/stage_pcm_sample_select.py" stage "$C8_SUCCESSOR" "$PCM_SAMPLE_CANDIDATE" \
  "$PCM_SAMPLE_COMPARE/result.json"
python3 "$p4/stage_p4_phy_reset_placement.py" "$FITTED_C8_SUCCESSOR" "$POSITIVE_B665_FIT" "$PHY_PLACEMENT_CANDIDATE"
quartus_sta -t "$p4/audit_p4_phy_reset_placement.tcl" hawkeye_prores_av1_fit "$PHY_RESET_TIMING"
```

The C2H follow-up captures each eligible BAR descriptor field before enabling the wide command-word registers. It applies the pending data alongside an immediately following GO and retains GO and ACK timing. It compared **102 external cycles** including consecutive writes, stale lease, exact result and marker bytes, and reset with a captured word pending. [Descriptor capture replay](c8-successor-c2h-descriptor-model.json)

The combined follow-up with all three changes reproduced the same six original camera outputs, both stock decodes, and **31.819 modeled fps** with **37.807 ms** maximum latency and zero 50 ms misses. The candidate needs its own signoff and physical run. [Combined follow-up](c8-successor-retime-model.json)

The `f93ca78a` full-clip model matched all 135 original access units, their timestamps, and both stock decodes. It sustained **31.988 modeled fps** with **38.886 ms** maximum release-to-host latency and zero 50 ms misses. Mean VMAF was **96.033**, with **95.214** p05 against the independent Lanczos reference also used for AV1. The complete HEVC bitstream and decoded picture hashes exactly matched the measured `3fbc067a` capture. The independently reproduced FPGA box surface scored **98.802** mean and **98.129** p05 as a separate reference. The local sustained-run host projection verified all 135 packet extents and both stock decodes of its first 60 pictures. [Full follow-up model](c8-retime-fullclip-native-replay.json) [Matched Lanczos score](c8-retime-fullclip-lanczos-quality.json) [Projected host receipt](c8-retime-sustained-host-projected.json)

The exact `f93ca78a` fit assembled and used 71,167 ALMs, 106,772 registers, 226 M20Ks, and 128 DSPs. It passed all six original named groups and the RUN and release checks. The earlier Bank A user setup group has closed. PCIe setup missed by **0.452 ns** through the BAR read decode and mux into the inferred 2×32 completion M20K, with −132.378 ns total negative slack. The Bank A PHY reset path bound to the two requested sites and missed by **0.277 ns**. The supplemental HIP audit stopped at the `payload_dma|rx_sample_error` binding before completing the related-clock census. The exact image remains outside hardware admission. [Routed retime receipt](c8-retime-routed-fit.json)

The registered Bank A launch stage captures its 320-bit payload and read or write strobe ahead of the final calibration gate. It preserves an in-flight command through wait states and allows same-edge refill. The directed replay checked 902 cycles, including 352 retire-and-refill edges and 80 consecutive issues. Its repeat-six board-top model matched the original HEVC bytes and both decoders at **31.893 modeled fps** with **38.487 ms** maximum latency. [Directed launch replay](c8-hmc-registered-launch-directed.json) · [Board-top launch replay](c8-hmc-registered-launch-model.json)

The joined Bank A launch and BAR snapshot candidate elaborated both RTL boundaries and completed the original six camera packets at **31.782 modeled fps** with **38.240 ms** maximum latency and zero 50 ms misses. Every packet and both decoder hashes matched `f93ca78a`. The full-clip replay completed all **135** original packets at **31.987 modeled fps**. The revised HIP audit times the capture objects collected for each corner and completes the related-clock census even when a named path has a binding error. [Combined staging](stage_c8_local_boundaries.py) · [Six-picture model](c8-local-boundaries-model.json) · [Full-clip model](c8-local-boundaries-fullclip-model.json)

The exact combined fit uses **71,358 ALMs**, **107,350 registers**, **225 M20Ks** and **128 DSPs**. Bank A's PHY reset setup passed at **+0.461 ns** and all six original named groups passed. PCIe setup missed by **0.246 ns** at the C2H private payload buffer's write enable. Two direct HIP captures also missed at the slow 0 °C corner. [Combined routed fit](c8-local-boundaries-routed-fit.json)

The follow-up makes the reset-independent payload write rely on the local `state` and `response_pending` registers. They still reset asynchronously, and every eligible slot is written before transport publication. The independent checker covered **1,614 exact bytes** across four completed transfers and matched **400 external cycles**, including reset, backpressure, short tails and fault quarantine. The fit deck adds periphery optimization for the two measured HIP destinations. The signoff times the original and replicated destinations across all four corners and keeps the full related-clock census. [Directed payload write test](c8-c2h-private-write-directed.json) · [Paired source staging](stage_c8_pcie_followup.py)

```sh
python3 "$p4/stage_c2h_private_write.py" "$P4_COMBINED/candidate/model-project" \
  "$C2H_PRIVATE_WRITE_TEST" --verilator "$VERILATOR"
python3 "$p4/stage_c8_pcie_followup.py" "$P4_COMBINED/candidate" "$P4_PCIE_FOLLOWUP/candidate"
python3 "$tests/qualify_timing_candidate.py" p4 replay "$CONTROL" "$P4_PCIE_FOLLOWUP/candidate/model-project" \
  "$SEALED_BLACKMAGIC_SIX" "$SEALED_BLACKMAGIC_SIX" "$P4_PCIE_FOLLOWUP/six" --single-pass-six \
  --jobs 1 --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
bash "$p4/run_c8_retime_signoff.sh" "$P4_PCIE_FOLLOWUP"
```

The `41926985` fit reduced PCIe setup TNS to **−16.582 ns**. The remaining PCIe and Bank A user setup limits are **−0.234 ns** in C2H reservation and **−0.242 ns** in host PIO admission. The Bank A PHY and original named paths passed. Both of the previous residual HIP captures passed, and the full related-clock census found **20** setup misses on other receive captures. [Exact fitted result](c8-pcie-followup-routed-fit.json)

The next deck combines a local C2H reservation register, a registered Bank A PIO grant, and one shared PCIe receive bank. The two existing consumers latch valid on their original edge with their own reset policy. The common bank holds data, SOP, EOP, error and BAR0 on that edge. Periphery routing optimization applies to the common bank. The targeted audit covers the mapped receive bits and the complete HIP clock pair. [C2H reservation regression](c8-c2h-reserve-boundary-directed.json) · [Bank A grant regression](c8-bank-a-pio-grant.md) · [Shared receive regression](c8-shared-hip-rx-directed.json)

```sh
python3 "$p4/test_c8_shared_hip_rx.py" "$P4_PCIE_FOLLOWUP/candidate/model-project" \
  "$P4_SHARED_RX_TEST" --verilator "$VERILATOR"
python3 "$p4/stage_c8_local_grants_shared_rx.py" "$P4_PCIE_FOLLOWUP/candidate" "$P4_REGISTERED_GRANTS/candidate"
python3 "$tests/qualify_timing_candidate.py" p4 replay "$CONTROL" "$P4_REGISTERED_GRANTS/candidate/model-project" \
  "$SEALED_BLACKMAGIC_SIX" "$SEALED_BLACKMAGIC_SIX" "$P4_REGISTERED_GRANTS/six" --single-pass-six \
  --jobs 1 --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
bash "$p4/run_c8_retime_signoff.sh" "$P4_REGISTERED_GRANTS"
```

The `4e0730f4` follow-up uses a registered C2H descriptor retirement event and a private, local Bank A reset release. Its exact six-picture replay matched every parent HEVC byte, both stock decoders, timestamps and modeled transport counts. Both new registers were present in the elaboration. It delivered **31.782 modeled fps**, with **38.240 ms** maximum release-to-host latency and zero 50 ms misses. The continuous twelve-picture smoke model delivered **31.893 modeled fps** and the exact host module compiled for the running farm kernel. The fit includes the placement hint for the remaining measured HIP status capture and audits the entire related clock pair. [Paired staging](stage_c8_retire_and_release.py) · [Descriptor test](c8-c2h-descriptor-retire-directed.json) · [Bank A test](c8-bank-a-native-release.md) · [Six-picture model](c8-retire-release-six-model.json) · [Smoke model and farm build](c8-retire-release-smoke-model.json)

The same deck completes the full **135-picture** Blackmagic model at **31.987 modeled fps**, with **39.364 ms** peak latency and zero 50 ms misses. The complete HEVC packet stream, both stock decodes, original PTS/DTS and every release and completion timestamp match the prior deck. The independent Lanczos comparison scores **96.033 mean / 95.214 p05 VMAF**. [Full-clip model and quality](c8-retire-release-fullclip-model.json)

```sh
python3 "$p4/stage_c8_retire_and_release.py" "$P4_REGISTERED_GRANTS/candidate" "$P4_RETIRE_RELEASE/candidate"
python3 "$tests/qualify_timing_candidate.py" p4 replay "$CONTROL" "$P4_RETIRE_RELEASE/candidate/model-project" \
  "$SEALED_BLACKMAGIC_SIX" "$SEALED_BLACKMAGIC_SIX" "$P4_RETIRE_RELEASE/six" --single-pass-six \
  --jobs 1 --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
bash "$p4/run_c8_retime_signoff.sh" "$P4_RETIRE_RELEASE"
```

The `b5f7c2f9` deck registers H2C BAR descriptor writes and separates Bank A private word storage from return publication. Its full 135-picture Blackmagic RTL replay matches the original ProRes packet extents and timestamps, every captured HEVC byte, both stock decoders, and every `4e0730f4` completion time. It delivers **31.987 modeled fps**, with **39.364 ms** peak latency and zero 50 ms misses. The independently scored byte-identical stream measures **96.033 mean / 95.214 p05 VMAF**. The Arria 10 fit closes the named descriptor, read-window, HIP, release, and two-hop PHY reset paths. Global setup still misses by **0.326 ns** on H2C completion status and **0.032 ns** on Bank A credit flow. [Stage source](stage_c8_h2c_and_read_window.py) · [Full replay and quality](c8-h2c-read-window-fullclip-model.json) · [Routed timing](c8-h2c-read-window-routed-fit.json)

The next candidate keeps accepted H2C transfers on their original cycle. It retires a malformed completion one edge later and blocks the following beat. Bank A samples calibration for queue admission and holds a replacement command if calibration disappears before the pending command retires. Raw calibration stops HMC issue immediately. The directed regression preserves read and write ownership through both forms of calibration loss and maintains three total owned commands and one warm issue per clock. The added four-corner audit checks the new boundaries and rejects a direct requester-to-status path. The related HIP census and existing P4 audits remain required. [H2C comparison](c8-h2c-completion-reject-directed.json) · [Bank A comparison](c8-bank-a-calibration-admission-directed.json) · [Timing audit](audit_c8_completion_calibration.tcl)

The paired `4c281f6e` RTL replay completes all six original pictures at **31.782 modeled fps**, with **38.240 ms** maximum completion latency and zero 50 ms misses. The 12-submission smoke replay sustains **31.893 modeled fps**, with **38.487 ms** peak latency and zero misses. Both runs match the `b5f7c2f9` HEVC bytes, stock decoders, transport counts, and release and completion times. The matching 96-release host fixture and Farm kernel module are ready for the smoke campaign after timing signoff. [Six-picture replay](c8-completion-calibration-six-model.json) · [Smoke replay and module build](c8-completion-calibration-smoke-model.json)

```sh
python3 "$p4/stage_c8_h2c_and_read_window.py" "$P4_RETIRE_RELEASE/candidate" "$P4_H2C_READ_WINDOW/candidate"
python3 "$p4/test_c8_h2c_completion_reject.py" "$P4_H2C_READ_WINDOW/candidate/model-project" \
  "$H2C_REJECT_TEST" --verilator "$VERILATOR"
python3 "$p4/test_c8_bank_a_calibration_admission.py" "$P4_H2C_READ_WINDOW/candidate/model-project" \
  "$BANK_A_ADMISSION_TEST" --verilator "$VERILATOR"
python3 "$p4/stage_c8_completion_calibration.py" "$P4_H2C_READ_WINDOW/candidate" \
  "$P4_COMPLETION_CALIBRATION/candidate"
python3 "$tests/qualify_timing_candidate.py" p4 replay "$CONTROL" "$P4_COMPLETION_CALIBRATION/candidate/model-project" \
  "$SEALED_BLACKMAGIC_SIX" "$SEALED_BLACKMAGIC_SIX" "$P4_COMPLETION_CALIBRATION/six" --single-pass-six \
  --jobs 1 --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
bash "$p4/run_c8_retime_signoff.sh" "$P4_COMPLETION_CALIBRATION"
```

```sh
python3 "$p4/test_c2h_descriptor_capture.py" "$FITTED_C8_SUCCESSOR/model-project" \
  "$C2H_DESCRIPTOR_TEST" --verilator "$VERILATOR"
python3 "$p4/stage_c8_successor_retime.py" "$FITTED_C8_SUCCESSOR" "$POSITIVE_B665_FIT" "$P4_RETIME/candidate"
python3 "$tests/qualify_timing_candidate.py" p4 replay "$CONTROL" "$P4_RETIME/candidate/model-project" \
  "$SEALED_BLACKMAGIC_SIX" "$SEALED_BLACKMAGIC_SIX" "$P4_RETIME/six" --single-pass-six \
  --jobs 1 --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
bash "$p4/run_c8_retime_signoff.sh" "$P4_RETIME"
```

The BAR completion follow-up gives each spare slot separate fabric registers for local, PIO, H2C, and C2H response data. A one-hot tag captures the source on the same edge as its data, and the existing read admission publishes that slot. The directed comparison matched **1,611 cycles**, including 518 accepted reads, 363 same-edge replacements, 760 transmit stalls, and 117 posted writes. The read response keeps its original cycle and snapshot. The paired candidate needs a joined camera replay and its own timing audit. [Directed BAR completion comparison](c8-bar-completion-split-directed.json)

```sh
python3 "$p4/test_bar_completion_sources.py" "$P4_RETIME/candidate/model-project" \
  "$P4_BAR_SPLIT_TEST" --verilator "$VERILATOR"
python3 "$p4/stage_bar_completion_sources.py" "$P4_RETIME/candidate" "$P4_BAR_SPLIT/paired" \
  --directed-receipt "$p4/c8-bar-completion-split-directed.json"
```
