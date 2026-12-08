# P8 and P9 native registered-row replay

The P8 and P9 row-register recipes change only the Bank A packed raster reader and the literal board identity. The candidate snapshots four adjacent samples before averaging, including the trailing word and read-error state. The existing native 16-write Bank A bridge, read-window scheduling, PCIe H2C and C2H ownership, input and output apertures, and timing constraints retain their original source bytes. These are source-only recipes.

The model releases the pinned 24-picture HEVC fixture on an absolute 32 Hz grid. It covers eight closed I/P/P GOPs with eight distinct decoded pictures. The native endpoint and DDR models check input fencing, slot ownership, both parities, result order, write completion, exact all-IDR output, older output lease overlap and the negative completion quarantine. It verifies every captured packet and reconstructs the output with FFmpeg. Supply JM using `--ldecod` for the second AVC decode. The HEVC replay also verifies libde265. The receipt records whether any modeled frame exceeds the declared 50 ms budget or backlog limit of two.

The compressed HEVC inputs are reused from the existing checked-in fixture. Supply the external independent PCM output oracles as `output-0.h264` through `output-23.h264` for AVC and `output-0.hevc` through `output-23.hevc` for HEVC. The respective fixtures in this directory pin every byte of all 24 output packets and the raw fixtures. No encoded PCM oracles or generated Quartus IP are included.

```sh
python3 loadouts/hawkeye/quartus/prepare.py "$HAWKEYE_ASSETS" "$SCRATCH/p8-row" \
    --profile hevc-avc-1080p-native-duplex-row-register
python3 loadouts/hawkeye/tests/hevc-pcm-native-replay/replay.py avc \
    "$SCRATCH/p8-row" "$P8_PCM_ORACLES" "$SCRATCH/p8-model" --ldecod "$JM_DECODER"

python3 loadouts/hawkeye/quartus/prepare.py "$HAWKEYE_ASSETS" "$SCRATCH/p9-row" \
    --profile hevc-hevc-1080p-native-duplex-row-register
python3 loadouts/hawkeye/tests/hevc-pcm-native-replay/replay.py hevc \
    "$SCRATCH/p9-row" "$P9_PCM_ORACLES" "$SCRATCH/p9-model"
```

The replay requires Verilator and FFmpeg, plus `dec265` for the HEVC output decoder check. Use `--verify-only` to materialize the source and fixture setup without invoking Verilator. The memory model uses 125 MHz codec, 200 MHz DDR and 250 MHz PCIe clocks, and 300 ns read and 80 ns write visibility delays. Report modeled cadence and route timing separately. The fitted application still needs physical ingress and paced qualification.

| Candidate | Exact outputs | Modeled output fps | Worst release-to-ACK | Comparison |
| --- | --- | --- | --- | --- |
| P8 HEVC to AVC, `90f5424e…` | 24/24 | 32.051375 | 44.807976 ms | [Absolute timing and byte hashes](../../quartus/hevc-avc-1080p-native-duplex-row-register/model-comparison.json) |
| P9 HEVC to HEVC, `eeea3ba2…` | 24/24 | 32.051336 | 44.730216 ms | [Absolute timing and byte hashes](../../quartus/hevc-hevc-1080p-native-duplex-row-register/model-comparison.json) |

Each run had peak backlog two, zero 50 ms misses and byte-identical encoded output to its native control. The P8 worst release-to-ACK was 59.280 µs longer and the P9 worst was 23.256 µs shorter on the matched schedule.

## P8 synchronous row memory

The `row-memory` variant uses two synchronous row stores and captures accepted DDR returns before their write-enable fanout. The `octet-read` variant moves lane selection into the synchronous read, applies the split CABAC context initialization, and builds one native memory bank while preserving Bank A write depth 16. Both retain the existing persona, coded bytes, lease addresses, and external Quartus asset pins. The fitted `row-register` profile remains available for timing comparison.

The new replay uses the same encoded fixture and absolute clock grid. Its external 32 Hz schedule measures modeled transport with the existing 30 Hz AVC VUI signaling and level limits. [PCM syntax and level audit](../audit_pcm_annexb.py)

For `octet-read` it also tests Bank B read and write refusal through the control mailbox and NO_SLOT for both native transfer directions. The guard checks that the PIO cursor, Bank A lease and native transfer counts remain unchanged. The board BFM rejects any Bank B DDR request. Use the output of the registered-row replay as the control for reporting absolute and release-relative event differences.

```sh
for variant in row-memory octet-read; do
    python3 loadouts/hawkeye/quartus/prepare.py "$HAWKEYE_ASSETS" "$SCRATCH/p8-$variant" \
        --profile "hevc-avc-1080p-native-duplex-$variant"
    python3 loadouts/hawkeye/tests/hevc-pcm-native-replay/replay.py avc \
        "$SCRATCH/p8-$variant" "$P8_PCM_ORACLES" "$SCRATCH/p8-$variant-model" \
        --variant "$variant" --ldecod "$JM_DECODER" --compare-control "$SCRATCH/p8-model/result.json"
done
python3 loadouts/hawkeye/tests/hevc-pcm-native-replay/reader_directed.py octet-read "$SCRATCH/p8-octet-reader"
```

The directed reader test uses an independent synthetic I420 oracle. It compares every accepted sample, address and interface cycle against the frozen registered-row leaf during clean, reset-cancel, descriptor rejection, RRESP and malformed RLAST cases.

| P8 variant | Exact outputs | Modeled output fps | Worst release-to-ACK | Comparison |
| --- | --- | --- | --- | --- |
| Same-width `096654c4…` | 24/24 | 32.051375 | 44.807976 ms | [Matched native replay](../../quartus/hevc-avc-1080p-native-duplex-row-memory/model-comparison.json) |
| Mixed-width `75170877…` | 24/24 | 32.051375 | 44.807976 ms | [Matched native replay and inactive Bank B guard](../../quartus/hevc-avc-1080p-native-duplex-octet-read/model-comparison.json) |

Both candidate replays matched the registered-row control's absolute and release-relative timing events, with peak backlog two and zero 50 ms misses. FFmpeg and JM19 matched the same I420 hash. Bank A fencing and the malformed completion quarantine passed. The synchronous memory mapping and the new native transport still need routed timing evidence.

## P9 mixed-width row memory

P9 `octet-read` uses the same checked reader, CABAC initialization and Bank A-only transport as P8. It retains the P9 HEVC encoder and ROMs, the 48 MiB Bank A aperture, 16 Bank A write credits, a 128-byte H2C limit, and four-beat C2H transport. The P9 recipe references the existing source providers and reuses the Bank B refusal and malformed-completion tests.

```sh
python3 loadouts/hawkeye/quartus/prepare.py "$HAWKEYE_ASSETS" "$SCRATCH/p9-octet" \
    --profile hevc-hevc-1080p-native-duplex-octet-read
python3 loadouts/hawkeye/tests/hevc-pcm-native-replay/replay.py hevc \
    "$SCRATCH/p9-octet" "$P9_PCM_ORACLES" "$SCRATCH/p9-octet-model" \
    --variant octet-read --compare-control "$SCRATCH/p9-model/result.json"
```

The octet replay delivered 32.051336 modeled fps with 44.730216 ms worst release-to-ACK. FFmpeg and libde265 matched the pinned I420. Absolute and release-relative timing events matched the registered-row P9 control. [Matched P9 replay and inactive Bank B guard](../../quartus/hevc-hevc-1080p-native-duplex-octet-read/model-comparison.json)

The candidate still needs its own RAM inference, routed timing and physical results.

## P8 explicit M20K variant

The `explicit-m20k` profile preserves the P8 octet datapath, one-bank transport and fixed firmware ABI. The HDL declares the Arria 10 mixed-width memory directly. The registered 128×32 write port and 512×8 byte read port share the Bank A clock. The isolated reader synthesized 16 M20Ks with this geometry. The inferred packed-index and grouped-byte controls did not infer the row memories on the same Quartus version. [Isolated memory and vendor-model proof](../../quartus/hevc-avc-1080p-native-duplex-explicit-m20k/isolated-memory-proof.json)

The included simulation-only port model implements the exact primitive parameters. It passed the same directed octet test as the installed vendor model. The reader scoreboard compares its data, addresses and cycle events against the registered-row reader. Pass the installed `altera_mf.v` to Icarus to independently check the hardware model.

```sh
iverilog -g2012 -s exact_primitive_tb -o "$SCRATCH/m20k.vvp" "$ALTERA_MF_V" \
    loadouts/hawkeye/tests/hevc-pcm-native-replay/rtl/exact_primitive_shared_clock_tb.sv
vvp "$SCRATCH/m20k.vvp"
python3 loadouts/hawkeye/tests/hevc-pcm-native-replay/reader_directed.py explicit-m20k "$SCRATCH/p8-explicit-reader"

python3 loadouts/hawkeye/quartus/prepare.py "$HAWKEYE_ASSETS" "$SCRATCH/p8-explicit" \
    --profile hevc-avc-1080p-native-duplex-explicit-m20k
python3 loadouts/hawkeye/tests/hevc-pcm-native-replay/replay.py avc \
    "$SCRATCH/p8-explicit" "$P8_PCM_ORACLES" "$SCRATCH/p8-explicit-model" \
    --variant explicit-m20k --ldecod "$JM_DECODER" --compare-control "$SCRATCH/p8-model/result.json"
```

The full native replay produced 24 exact outputs at 32.051375 modeled fps with 44.807976 ms maximum release-to-ACK, two waiting pictures and zero 50 ms misses. FFmpeg and JM matched the pinned I420. The receipt records absolute and release-relative phase deltas and the inactive Bank B checks. [Full P8 comparison](../../quartus/hevc-avc-1080p-native-duplex-explicit-m20k/model-comparison.json)

The complete image still needs its own routed timing and physical evidence.

## P8 registered AR address variant

The `ar-lookahead` profile starts its first address on the existing fetch-admission edge, holds the registered offer under a stall, and advances only on an accepted AR. It increments within each plane, changes base at the two chroma boundaries, and retains bottom-edge clamping. The explicit M20Ks and shared port model carry forward. The isolated address proof checked 1,566,720 addresses at four legal bases and the reader scoreboard matched accepted samples and cycles, including reset and response faults. [Reader address and timing proof](../../quartus/hevc-avc-1080p-native-duplex-ar-lookahead/address-proof.json)

```sh
python3 loadouts/hawkeye/quartus/prepare.py "$HAWKEYE_ASSETS" "$SCRATCH/p8-ar" \
    --profile hevc-avc-1080p-native-duplex-ar-lookahead
python3 loadouts/hawkeye/tests/hevc-pcm-native-replay/replay.py avc \
    "$SCRATCH/p8-ar" "$P8_PCM_ORACLES" "$SCRATCH/p8-ar-model" \
    --variant ar-lookahead --ldecod "$JM_DECODER" --compare-control "$SCRATCH/p8-explicit-model/result.json"
```

The native AR replay produced 24 exact AVC captures at 32.051375 modeled fps with a 44.807976 ms maximum release-to-ACK, two waiting pictures and zero 50 ms misses. The comparison includes FFmpeg and JM and all event deltas relative to the explicit-memory control. [Matched native AR replay](../../quartus/hevc-avc-1080p-native-duplex-ar-lookahead/model-comparison.json)

The complete image still needs an exact fit with the Bank A address path and remaining PCIe C2H timing checks.

## P9 explicit M20K with registered AR

The P9 `ar-lookahead` profile shares the checked P8 explicit mixed-width M20K reader and registered AR address source. It preserves the P9 HEVC encoder, header and prefix ROMs, 48 MiB Bank A layout, and PCIe transport. The replay uses the same 24-picture HEVC fixture and its independent output oracles. It compares the exact source and destination leases, Bank B refusal, malformed-completion quarantine, and per-picture timestamps against the P9 octet control.

```sh
python3 loadouts/hawkeye/quartus/prepare.py "$HAWKEYE_ASSETS" "$SCRATCH/p9-ar" \
    --profile hevc-hevc-1080p-native-duplex-ar-lookahead
python3 loadouts/hawkeye/tests/hevc-pcm-native-replay/replay.py hevc \
    "$SCRATCH/p9-ar" "$P9_PCM_ORACLES" "$SCRATCH/p9-ar-model" \
    --variant ar-lookahead --compare-control "$SCRATCH/p9-octet-model/result.json"
```

The P9 AR RTL replay reproduced 24 exact HEVC outputs and matched all 240 timestamps of the P9 octet control. FFmpeg and libde265 reconstructed the same pinned I420 output. Modeled cadence was 32.051336 fps with 44.730216 ms worst release-to-ACK, two waiting pictures and zero 50 ms misses. [Matched P9 AR and fault proof](../../quartus/hevc-hevc-1080p-native-duplex-ar-lookahead/model-comparison.json)

P9 requires its own Quartus memory mapping and routed timing evidence.

## P8 band-base progression and C2H validation

This profile starts from P8 `5958dbe6`. It computes the next luma and chroma band bases when the last column starts, after the current addresses are captured. Successful publication and band ownership still wait for the final read return. The PCIe C2H command stages its extent checks before accepting DDR work. Four-beat reads, exact byte strobes, final marker order and acknowledged slot releases retain their existing interfaces.

```sh
python3 loadouts/hawkeye/quartus/prepare.py "$HAWKEYE_ASSETS" "$SCRATCH/p8-band-c2h" \
    --profile hevc-avc-1080p-native-duplex-band-base-c2h-validation
python3 loadouts/hawkeye/tests/hevc-pcm-native-replay/reader_directed.py \
    band-base-c2h-validation "$SCRATCH/p8-band-reader"
python3 loadouts/hawkeye/tests/hevc-pcm-native-replay/c2h_validation_directed.py \
    "$SCRATCH/p8-ar" "$SCRATCH/p8-band-c2h" "$SCRATCH/p8-band-c2h-directed"
python3 loadouts/hawkeye/tests/hevc-pcm-native-replay/replay.py avc \
    "$SCRATCH/p8-band-c2h" "$P8_PCM_ORACLES" "$SCRATCH/p8-band-c2h-model" \
    --variant band-base-c2h-validation --ldecod "$JM_DECODER" \
    --compare-control "$SCRATCH/p8-ar-model/result.json"
```

The full native replay produced 24 exact AVC pictures across eight closed I/P/P input GOPs. FFmpeg and JM independently matched the pinned I420. The modeled cadence remained 32.051375 fps. Worst scheduled release to DMA ACK was 44.807976 ms and the deliberately held slot was free within 46.408584 ms. The backlog peaked at two and all 24 pictures met the 50 ms deadline. The absolute release grid was identical. Among the 240 compared timestamps, the largest shift was +410 ns at PCM start. DMA acknowledgements and slot releases moved by −88 to +48 ns. [Matched replay](../../quartus/hevc-avc-1080p-native-duplex-band-base-c2h-validation/model-comparison.json)

The reader matched all five directed cases. The C2H regression checks both slot parities and requires rejection of a short host span, bad DDR status, wrong DDR ID and premature RLAST. The routed audit confirmed removal of both targeted paths. Global setup still misses on Bank A verification and PCIe C2H payload storage. [Named timing audit](../../quartus/hevc-avc-1080p-native-duplex-band-base-c2h-validation/timing/audit_band_base_c2h.tcl) · [Routed receipt](../../quartus/hevc-avc-1080p-native-duplex-band-base-c2h-validation/timing/routed-receipt.json)

## P8 verification and response pipeline

This profile registers the Bank A verification comparison and the C2H returned payload before storing it. The directed checks cover two parities, adjacent DDR returns, masked corruption, and malformed response quarantine. The board-top RTL replay produced 24 byte-exact AVC pictures, and FFmpeg and JM matched the pinned I420. Its 32 Hz release grid matched the earlier control, with 45.158 ms maximum release-to-acknowledgment delay and zero 50 ms misses. [Exact source and model proof](../../quartus/hevc-avc-1080p-native-duplex-verify-response/model-comparison.json)

```sh
python3 loadouts/hawkeye/quartus/prepare.py "$HAWKEYE_ASSETS" "$SCRATCH/p8-verify-response" \
    --profile hevc-avc-1080p-native-duplex-verify-response
python3 loadouts/hawkeye/tests/hevc-pcm-native-replay/replay.py avc \
    "$SCRATCH/p8-verify-response" "$P8_PCM_ORACLES" "$SCRATCH/p8-verify-response-model" \
    --variant verify-response --ldecod "$JM_DECODER" \
    --compare-control "$SCRATCH/p8-band-c2h-model/result.json"
```

After routing the exact profile, run the same four-corner audit with `verify-response`. It adds checks from the Bank A write store to captured operands and from those operands to the mismatch stage. It also checks the C2H FIFO-to-response and response-to-payload stages and records any surviving direct path. Review setup and hold with the global timing report. [Named timing audit](../../quartus/hevc-avc-1080p-native-duplex-band-base-c2h-validation/timing/audit_band_base_c2h.tcl)

```sh
quartus_sta -t "$AUDIT_SCRIPT" hawkeye_prores_av1_fit "$FRESH_AUDIT" verify-response
```

The exact verification and response profile assembled. The new comparison and C2H response stages passed their named setup checks. The routed image still misses Bank A setup by 1.350 ns at the retirement token, PCIe setup by 0.359 ns at response arbitration, and the remaining direct write verification path by 0.522 ns. [Routed timing and endpoints](../../../../benchmarks/hawkeye/hevc-avc-1080-native-verify-response-fit.json)

The read-token follow-up precomputes the DDR return metadata as each request enters the ordered FIFO. The directed comparison exercises three and sixteen outstanding credits, simultaneous DDR read and write responses, malformed return quarantine, and reset recovery. [Cycle-by-cycle receipt](p8-read-token-directed.json)
