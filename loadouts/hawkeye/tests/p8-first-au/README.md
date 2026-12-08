# HawkEye P8 first-access-unit replay

These tests exercise the 1080p HEVC-to-AVC diagnostic traces for Bank A write verification, codec scratch reads, and frame tags. The bounded RTL model uploads the exact 1,945-byte synthetic HEVC access unit in 487 host writes and reads it back in 61 native memory lines. It uses the production trace and bridge RTL from each prepared profile with a simulated memory and virtual JTAG stub.

## Run the two models

Use Python 3.11 or newer, Verilator with timing support, Make, and a C++ toolchain. Set `REPO` to an absolute checkout path, `ASSETS` to the checked external asset directory described in the [Quartus preparation instructions](../../quartus/README.md), and `RUN` to an absolute work directory. Use new directories for the prepared projects and simulation output. These commands work from any working directory.

```sh
tests="$REPO/loadouts/hawkeye/tests/p8-first-au"
quartus="$REPO/loadouts/hawkeye/quartus"
control=hevc-avc-1080p-first-au-trace
candidate=hevc-avc-1080p-first-invalid

python3 "$quartus/prepare.py" --profile "$control" "$ASSETS" "$RUN/control-project"
python3 "$quartus/prepare.py" --profile "$candidate" "$ASSETS" "$RUN/candidate-project"
python3 "$tests/test_compare.py"
python3 "$tests/replay.py" "$RUN/control-project" "$RUN/control" --profile "$control"
python3 "$tests/replay.py" "$RUN/candidate-project" "$RUN/candidate" --profile "$candidate" \
    --reference-trace "$RUN/control/replay.log"
```

The replay checks the prepared base identities and hashes every compiled production leaf against its recipe. Each output directory contains `build.log`, `replay.log`, and a JSON receipt. The second run checks all 672 legacy CSR words against the first, across seven cases. These cover clean readback, a changed codec signature, overwrite, stale tag, a truncated packet, epoch mismatch, and stored corruption. Directed duplicate-return, wrong-mask, and wrong-address cases also check the first invalid record. The comparator unit tests exercise classification, capture completeness, tag binding, and fault decoding.

The fixture is the first synthetic access unit of the restricted HEVC eight-GOP replay. Its SHA-256 is `09de935038dd195d3a9afc61dd21de7d80b404a7d46cb62e32e52114fced0055`. The unmodified fixture is checked before either model runs. The testbench models the transport and substitutes frame status and output size. Codec correctness, routed timing, and physical DDR behavior require separate evidence.

## Exercise the PIO write fence

```sh
python3 "$tests/replay.py" "$RUN/candidate-project" "$RUN/pio-observer" --profile "$candidate" --pio-observer
```

This model drives the exact packet through the production PIO mailbox, host CDC, EMIF bridge and first-invalid observer. Its four cases use injected memory behavior. A repeated raw return with no read debt leaves all 487 writes qualified. A later write that changes an already verified, unmasked byte leaves the stored signature exact and changes the subsequent scratch read. A rejected selected-byte write verification followed by a retry triggers the passive observer's duplicate-order record after two host successes and one rejection. The injections check which observations the model can distinguish. A physical root cause requires its own capture.

## Compare a saved capture

```sh
python3 "$tests/compare.py" "$RUN/candidate/replay.log" --model "$candidate"
python3 "$tests/compare.py" "$CAPTURE" --tag "$GENERATION" "$STREAM_EPOCH" "$SEQUENCE"
```

For the second command, use the accepted descriptor's generation, stream epoch, and sequence from the same capture. The comparator expects a completed `P8_FIRST_AU_DUMP_PASS` transcript with `P8_FIRST_AU_EXPECTED_TAG` and all 96 `P8_FIRST_AU 0 INSTANCE ADDRESS VALUE` words. Instances 21 and 22 supply the stored and codec read signatures, and instance 23 supplies the descriptor tag and result. Addresses and words are hexadecimal. An incomplete or duplicate dump fails. A captured descriptor mismatch, an unqualified snapshot, or a value different from the fixture is reported as its own classification.

The optional six `P8_FIRST_INVALID_RAW 0 21 ADDRESS VALUE` records cover registers `0x2c` through `0x31`. They contain the schema ID, first invalid decision with expected ordinal, expected and observed line offsets, observed byte mask, expected byte mask, and native verification state. The three directed faults in the model latch expected word index 2. Their observed byte mask or line offset distinguishes them.

Use `--upload-tag "$GENERATION" "$STREAM_EPOCH" 0` in place of `--tag` to read the first invalid snapshot captured during upload. It expects the one six-word `P8_FIRST_INVALID_UPLOAD_RAW` record with its context and sampled cursor. The generation and epoch identify the planned descriptor. The upload observation can complete before the board accepts that descriptor.
