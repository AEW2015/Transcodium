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
