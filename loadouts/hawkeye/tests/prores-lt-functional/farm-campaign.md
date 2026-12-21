# Blackmagic farm campaign

The camera packager supports a three-second P1 replay with six pictures, a three-second P4 replay with twelve pictures, and a separate 600-second P4 replay with 60 distinct pictures. Each profile releases at 32 Hz. The 600-second profile uses its own installed command and firmware filename. The three-second profiles qualify the route and restoration before the longer paced run.

The [camera campaign CLI](../../transcoder/bench/camera_native_campaign.py) and [fixed camera packager](../../transcoder/bench/camera_native_farm.py) use the tracked [installer template](../../transcoder/bench/native_dma/slots/host/install_farm_duplex.py.in), [host wrapper](../../transcoder/bench/native_dma/slots/host/farm_duplex_capture.py), and [capture parser](../../transcoder/bench/native_dma/farm_paced_capture.py). Building a camera bundle no longer requires the lab scratch copies of `stage_fixed_farm.py`, `stage_host.py`, or `stage_transport.py`.

## Prepare the exact native host

Use the original-camera fixture and the matching fitted source manifest from the [camera replay commands](README.md#three-second-native-dma-smoke). The native host builder accepts `--seconds 600` for the verified 60-picture P4 group. Compile the staged Makefile and C/header files against the recorded farm kernel in a private, unprivileged build directory. Record the actual kernel release, the exact image base ID, the SHA-256 of `host-source.json`, the filename-to-SHA-256 map of every compiled source, the module SHA-256, and its GNU build ID. The receipt keys are `kernel_release`, `base_id`, `host_source_sha256`, `compiled_sources`, `module_sha256`, and `module_build_id`.

For the same-base 600-second HEVC host, the native packager can also use a completed full135 P4 model. Supply its `result.json`, the original 135-picture split fixture, and the sealed 60-picture native fixture. The packager verifies the paired source identity, complete replay trace, original timestamps, all 135 input and output packets, and the cadence. It decodes the exact first 60 captured access units with both stock decoders and binds the full model and prefix measurements into the host record.

```sh
python3 loadouts/hawkeye/transcoder/bench/prepare_prores_camera_native.py \
  "$P4_FIXTURE_60" "$P4_FIT/preparation.json" "$P4_FULL_MODEL/result.json" "$P4_HOST_60" \
  --seconds 600 --full-clip-source "$ORIGINAL_PACKETS_135" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
```

The local `3fbc067a` projection verified all 135 packet boundaries, the first 60 decoded pictures, and all 60 paired payloads in the 292,316,940-byte firmware. This exact image missed global setup, so hardware admission remains open. [Projected P4 host receipt](p4-address/c8-successor-sustained-host-projected.json)

Run the [camera timing audit](audit_timing.py) with Quartus 26.3 in the environment that can access the completed fit deck and licensed `quartus_sta`. Set `ROUTE` to `p1` or `p4`. Point `FIT` at the staged `fit-project` and `COMPILE_LOG` at the successful `quartus_sh --flow compile` transcript. Use a fresh `TIMING` output directory.

```sh
tests=loadouts/hawkeye/tests/prores-lt-functional
python3 "$tests/audit_timing.py" "$ROUTE" "$FIT" "$COMPILE_LOG" "$TIMING"
GLOBAL_TIMING="$TIMING/routed-timing.json"
NAMED_TIMING="$TIMING/bound-audit.json"
```

The global receipt records worst setup, hold, recovery, removal and minimum-pulse-width slack from the compiled TimeQuest summary. The named audit checks setup and hold at four corners for BAR and Bank A readback paths plus the direct HIP clock pair on P1. It checks H2C, C2H, Bank A read address and return, and codec egress on P4. Negative slack in either receipt keeps the exact image out of the hardware campaign.

For progressive 128 KiB AV1, use the matched wide Linux profile and the six-picture wide board model receipt. The adapter checks the all-intra scheduler policy, read-only C2H capability, sealed Linux source inventory, original camera packets and AV1 capture. Prepare the smoke bundle under its own farm profile. The three-second q120, q118 and q116 profiles replay six original packets with all-intra output. The ten-minute q118 and q116 profiles each use their own firmware and fixed command. They retain all sixty AV1 packets in the group and one compact timing record for each of the 19,200 exact outputs.

```sh
python3 loadouts/hawkeye/transcoder/bench/prepare_wide_av1_camera_campaign.py \
  "$WIDE_PROFILE" "$ORIGINAL_FIXTURE" "$WIDE_MODEL_RECEIPT" "$WIDE_CAMPAIGN"
HOST="$WIDE_CAMPAIGN/host"
FIXTURE="$WIDE_CAMPAIGN/fixture"
```

Build the sustained profile after the matched 60-picture RTL replay. The wide camera packager can derive a three-second smoke from that same exact run. Pass `--model-capture "$Q118_BOARD_MODEL_60/capture.obu"` and use the original six-picture fixture. It verifies all 60 release timestamps and checks the captured prefix against the independent six-picture oracle. The sustained builder binds the exact candidate model and checks the smoke driver's source against its paired profile.

```sh
python3 loadouts/hawkeye/transcoder/bench/prepare_q118_sustained_campaign.py \
  "$WIDE_PROFILE" "$ORIGINAL_PACKETS_60" "$Q118_CAMERA_ORACLE_60" \
  "$Q118_BOARD_MODEL_60" "$WIDE_CAMPAIGN/host" "$WIDE_CAMPAIGN_60"
HOST="$WIDE_CAMPAIGN_60/host"
FIXTURE="$WIDE_CAMPAIGN_60/fixture"
```

```sh
campaign=loadouts/hawkeye/transcoder/bench/camera_native_campaign.py
python3 "$campaign" "$HOST" prepare "$FIXTURE" "$STAGING"
python3 "$campaign" "$HOST" stage-admin "$SOF" "$GLOBAL_TIMING" "$NAMED_TIMING" \
  "$MODULE" "$FARM_BUILD_RECEIPT" "$STAGING" --expiry "$UTC_CUTOFF"
```

Both timing receipts must bind the exact assembled image and pass their routed and named checks. The packager rehashes the TimeQuest summary, original-camera firmware, module and compiled source inputs. It binds the checks, firmware, duration, PCIe read request size and module build receipt into the packaged permit. The farm wrapper checks the configured read request size before touching BAR0 or loading the module. The generated installer grants only the exact duration command for the `farmer` operator through the supplied UTC cutoff. Install the reviewed files from `$STAGING/admin` on the farm with the matching kernel and an administrator account.

```sh
sudo /usr/bin/python3 /path/to/reviewed-stage/install_farm_native.py \
  /path/to/reviewed-stage /path/to/reviewed-stage --grant-operator farmer
```

## Verify the physical camera capture

Pass the board journal and its matching image, audits, module and transcripts to `verify_prores_camera_native.py`. The verifier checks each retained or repeated encoded packet, both stock decoders, programmed image identity, the farm terminal fence and board restoration. It reports the three-second result as a smoke run. The receipt separately records whether the capture met the 600-second duration.

```sh
python3 loadouts/hawkeye/transcoder/bench/verify_prores_camera_native.py \
  "$HOST" "$CAPTURE" "$ENCODED_GROUP" --ffmpeg "$FFMPEG" \
  --image "$SOF" --timing "$STAGING/admin/timing-receipt.json" \
  --named-audit "$NAMED_TIMING" --module "$MODULE" --campaign "$RESULT" \
  --farm-log "$FARM_LOG" --farm-exit "$FARM_EXIT" > "$RECEIPT"
python3 loadouts/hawkeye/transcoder/bench/mux_prores_camera_output.py \
  "$RECEIPT" "$ENCODED_GROUP" "$PLAYBACK_MP4" --ffmpeg "$FFMPEG" --ffprobe "$FFPROBE"
```

Pass `--dec265 "$DEC265"` when verifying HEVC. The muxer stream-copies the retained original pictures and verifies every packet timestamp, the 30000/1001 rate and the 1080p output geometry. [HawkEye diagnostic AV1 board receipt](../../../../benchmarks/hawkeye/physical-blackmagic-lt-av1-1080-diagnostic.json)

## Staged SRAM lab

The tracked [SRAM campaign runner](../../transcoder/bench/run_sram_campaign.py) receives the camera profile directly. Use a lab worktree under the filesystem root mounted as `/workspace` in Quartus. Stage the tracked `transcoder/bench/hawkeye_codec_campaign.tcl`, `transcoder/bench/restore_native_sram.tcl` and `transcoder/shell/hawkeye_jtag_replay.tcl` at the same relative paths under that lab worktree. The candidate SOF, staging directory and output directory must also be under the mounted workspace.

The existing board installation supplies these untracked support files:

- In the mounted workspace root, `jtag-isolated.py` selects the board cable and the shared JTAG lock.
- In the lab worktree, `ddr4_probe/setup_bank_b_clock.tcl`, `ddr4_probe/read_traffic_test.tcl`, `clockchip_probe/si5338_io.tcl`, `sfp_fabric_probe/read_status.tcl`, and `scripts/jtag_cable.tcl` supply the reviewed clock and link probes.
- In `hawkeye-native-validation-2de69ca` at the workspace root, `read_native_link.tcl`, its `pcie-native/scripts/jtag_cable.tcl`, and the archived `pcie-native-sg/build/pcie-native-sg.crXYHJNl/output_files/hawkeye_pcie_native.sof` restore and verify the original SRAM state. The restore SOF is pinned to SHA-256 `09e36359a15b78931f86d10afa7df67ea8441f85c68e274f9e423f3d15454c67`.
- In `hawkeye-validation-20261206` at the workspace root, `clock/clockchip_probe/output_files/clockchip_probe.sof` supplies the clock save and restore image. Its SHA-256 is `5bcee8b239f30b8d31e400e685d33c209ef39a00d6c973b455dcee1b15dc06ce`.

The tracked files reproduce the camera bundle, grant and campaign scripts. Physical bring-up also requires those installed lab probes and two archived bitstreams. The runner checks their pinned board state and restoration before accepting a result. Select the farm with the SSH destination in `HAWKEYE_FARM_HOST`. Set `HAWKEYE_FARM_IDENTITY` to the existing private key path when using a direct address that needs an explicit SSH identity.

```sh
python3 "$campaign" "$HOST" run "$SOF" "$STAGING" "$RESULT" --lab "$LAB"
python3 loadouts/hawkeye/transcoder/bench/test_camera_native_campaign.py
```

The offline tests reject out-of-profile durations, changed firmware or module sources, failed or stale named timing, and a negative fitted timing corner. They also check that the generated permit binds the reviewed image, timing, firmware, and module.

The userspace scheduler mock accepts the profile's compiled fixture count and output limits. Run it against the staged C source and exact prepared firmware. Use `--all-keyframes` for the HEVC camera profile. Passing `/dev/null` exercises every modeled completion without writing a ten-minute lossless payload journal. The restricted AV1 and 60-picture HEVC host profiles each completed 19,200 modeled releases. Both rejected all nine injected marker, integrity, ordering and timeout faults before an unsafe release.

```sh
mock_dir=$(mktemp -d)
cp loadouts/hawkeye/transcoder/bench/native_dma/slots/host/hawkeye_paced_two_slot_test.c "$mock_dir/test.c"
cc -std=c11 -O2 -Wall -Wextra -Werror -I"$HOST" "$mock_dir/test.c" \
  "$HOST/hawkeye_paced_two_slot.c" -o "$mock_dir/paced-test"
"$mock_dir/paced-test" "$FIRMWARE" /dev/null --all-keyframes
```

The original-camera q116 source path prepares its paired fit and model decks
from the c011 coordinates and transport. It uses its own six-picture oracle,
firmware, and fixed three-second grant. The exact model and farm module are
recorded below. Fit and audit that specific image before staging a grant.
[Model and decoders](../../transcoder/av1/mode/stripe_quality/p1-q116-camera-board-result.json)
[Farm module](../../transcoder/av1/mode/stripe_quality/p1-q116-camera-farm-build.json)

```sh
stripe=loadouts/hawkeye/transcoder/av1/mode/stripe_quality
python3 "$stripe/stage_p1_q116_smoke.py" capture "$PACKETS" "$SCALER_NV12_SIX" "$Q116_ENCODER" "$ORACLE" --ffmpeg "$FFMPEG"
python3 "$stripe/stage_p1_q116_smoke.py" stage "$C011_PROFILE" "$Q116_PROBE" "$PACKETS" "$ORACLE" "$Q116_PROFILE"
python3 "$stripe/replay_p1_wide_av1.py" "$Q116_PROFILE" "$PACKETS" "$ORACLE/camera-q116.obu" "$Q116_BOARD" \
  --oracle-receipt "$ORACLE/oracle.json" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 loadouts/hawkeye/transcoder/bench/prepare_wide_av1_camera_campaign.py \
  "$Q116_PROFILE" "$ORIGINAL_FIXTURE" "$Q116_BOARD/result.json" "$Q116_CAMPAIGN"
```

Use the same q116 paired deck to check sixty consecutive original pictures in the board-top model. The oracle generator verifies the full 135-picture q116 capture and the first sixty scaler surfaces against the unchanged camera input. Its first six AV1 packets match the paired smoke. [Sixty-picture q116 oracle](../../transcoder/av1/mode/stripe_quality/p1-q116-sixty-oracle.json)

```sh
python3 "$stripe/capture_p1_q116_sixty.py" "$PACKETS_SIXTY" "$Q116_FULL_CAPTURE" "$Q116_ORACLE_SIXTY" --ffmpeg "$FFMPEG"
python3 "$stripe/replay_p1_wide_av1.py" "$Q116_PROFILE" "$PACKETS_SIXTY" \
  "$Q116_ORACLE_SIXTY/camera-q116-sixty.obu" "$Q116_BOARD_SIXTY" --sixty \
  --oracle-receipt "$Q116_ORACLE_SIXTY/oracle.json" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

Prepare the q116 ten-minute host from the verified paired model and the six-picture q116 smoke host. The 600-second grant binds the exact image, module, firmware and all 19,200 releases at 32 Hz. The repeating group covers the original first sixty pictures and preserves their source timestamps in the manifest. [Offline q116 host validation](../../transcoder/av1/mode/stripe_quality/p1-q116-sustained-host-model.json)

```sh
python3 loadouts/hawkeye/transcoder/bench/prepare_q118_sustained_campaign.py \
  "$Q116_PROFILE" "$PACKETS_SIXTY" "$Q116_ORACLE_SIXTY" \
  "$Q116_BOARD_SIXTY" "$Q116_CAMPAIGN/host" "$Q116_CAMPAIGN_60" --qindex 116
HOST="$Q116_CAMPAIGN_60/host"
FIXTURE="$Q116_CAMPAIGN_60/fixture"
```

The same builder accepts a complete paired q116 model in place of `"$Q116_BOARD_SIXTY"` with the extra option `--full-clip-source "$ORIGINAL_FIXTURE_135"`. It checks all 135 original packets and their timing, then retains the byte-exact opening group verified by the sixty-picture oracle.

## One complete Blackmagic clip

The full-clip profile submits the 135 original UHD ProRes LT packets once at 32 Hz. The fixed administrator command uses `--seconds 5` as its profile selector. The module and verifier require exactly 135 releases and retain the original 30000/1001 presentation timestamps in the source map.

The timing-qualified restricted AV1 image can use an offline oracle made from the full decoder and scaler RTL capture and the standalone restricted encoder RTL. Its first six packets must match the previous physical campaign. The q116 and HEVC host profiles require their complete joined board-top replays and corresponding routed timing audits.

```sh
bench=loadouts/hawkeye/transcoder/bench
tests=loadouts/hawkeye/tests/prores-lt-functional
python3 "$tests/restricted_fullclip_oracle.py" "$FULL_SCALE_REPLAY" "$FULL_ORACLE" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
python3 "$bench/prepare_full_camera_native.py" "$FULL_ORACLE/fixture" "$MODEL_PROJECT" \
  "$FULL_ORACLE/result.json" "$PILOT_HOST" "$FULL_PROFILE" --restricted-oracle
python3 "$bench/camera_native_campaign.py" "$FULL_PROFILE/host" prepare "$FULL_ORACLE/fixture" "$FULL_STAGING"
```

The host uploads the compressed ProRes access units and retrieves the encoded output through PCIe DMA. The driver fills each host DMA buffer with a sentinel before starting the transfer and checks the sequence, completion marker and nonce. It compares the returned bytes against the offline oracle and journals the same DMA bytes. The physical verifier binds the journal to the programmed SOF, kernel module, exact firmware and restored link state.

After physical verification, score the captured elementary stream against the independent 1080p reference whose samples matched the FPGA scaler. The scorer requires a complete physical PCIe journal and checks every presentation index before measuring mean VMAF, nearest-rank p05, PSNR and SSIM offline at the original cadence.

```sh
python3 "$tests/score_physical_fullclip.py" "$PHYSICAL_RECEIPT" "$DMA_ELEMENTARY_STREAM" \
  "$FULL_SCALE_REPLAY/reference-1080p.nv12" "$FULL_QUALITY" --ffmpeg "$FFMPEG"
```
