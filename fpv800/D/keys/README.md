# D keyframe checks

These tests inspect the native 854×480 at 30 fps D recordings. The source is I420. AV1 uses an 896×512 coded surface with the top-left 854×480 area signaled for rendering. Frame numbers are zero-based within each window.

| Capture group | Pictures per clip | Key indices | Input |
| --- | ---: | --- | --- |
| boardD | 30 | 0 | 16 files plus a prerecorded camera window |
| boardD-key1 | 30 | 0 through 29 | 16 files |
| boardD-key6 | 30 | 0, 6, 12, 18, 24 | 16 files |
| boardD-key15 | 30 | 0, 15 | 16 files |
| boardD-repair | 30 | 0, 11 | 16 files |
| boardD-extended | 90 | 0, 30, 60 | Bando, beginning at source frame 405 |
| boardD-cut | 90 | 0, 30, 45, 75 | Same Bando window, key requested at the splice |

The host selects the key bit in each submitted frame ID. Frame 11 models a two-tick request delay after losing picture 9. The cut example requests a key at source frame 450 and restarts the usual 30-frame interval from that point. The requests are scheduled before encoding. The loss replay runs offline and does not measure a feedback path, radio loss or receiver-to-encoder response time.

## Results on recorded hardware streams

All 83 streams passed the header and reference checks. The 2,610 pictures contained 648 keys, including the 83 initial keys. Each decoder restarted successfully at every one of the 565 later keys, covering 8,674 decoded suffix pictures per decoder. The hardware rolling checks agreed with 1,272,176,640 reconstructed reference bytes per decoder.

| Schedule | Exact recovery after loss at tick 9 | Clips recovered | Changed display ticks out of 480 | Mean luma error on ticks 10–29 |
| --- | --- | ---: | ---: | ---: |
| One key at the beginning | Unresolved within 700 ms | 0 / 16 | 336 | 6.128 |
| Every 15 frames | Tick 15, 200 ms | 16 / 16 | 96 | 1.587 |
| Every 6 frames | Tick 12, 100 ms | 16 / 16 | 48 | 0.639 |
| Requested at tick 11 | Tick 11, 66.7 ms | 16 / 16 | 32 | 0.323 |
| Every picture | Tick 10, 33.3 ms | 16 / 16 | 15 | 0 |

Both decoders agreed on all 2,349 received pictures across the 81 loss replays. At the tested loss position, the requested key restored exact decoder output one tick before the six-frame schedule. The time to a periodic key depends on which picture is lost. The all-key replay of Freestyle Peak held an identical prior picture, which explains the 15 changed ticks across 16 clips. The separate prerecorded-camera baseline still differed at tick 29.

Both Bando runs permitted independent starts at every requested key. At source frame 450 the baseline emitted an inter picture and the forced stream emitted a 3,224-byte key. Only two of the first 45 decoded pictures matched between the separately captured streams. This comparison establishes syntax and random access. Quality differences may also reflect different backpressure before the cut.

## What gets checked

1. Match the D image, host adapter, scene, file hash and sample range. Verify each stream and trace digest, ordinal, frame ID, profile, key bit, one-request transfer, Q index 160 and zero external reference bytes.
2. Parse each packet's length-delimited AV1 OBUs. Each key carries a temporal delimiter, a sequence header and a frame. Inter packets carry a temporal delimiter and a frame. FFmpeg `trace_headers` independently checks the frame type, visibility, quantizer, render geometry, sequence dimensions and inter reference signaling.
3. Decode the complete stream independently with dav1d and libaom using one thread each. For each decoder, convert every full coded surface to ordered 272-byte records, check chroma constancy and compare the reconstructed rolling check with the hardware LAST field. The two raw decoded streams must agree byte-for-byte. This checks reference write data. It does not inspect the physical RAM contents.
4. At every key after picture 0, start each decoder afresh on the exact remaining packet bytes. No preceding frame, side information or separate sequence header is supplied. Every remaining output picture, including the padding, must match the corresponding uninterrupted decode.

## Single-picture loss

For each 30-frame stream, remove all bytes of picture 9, including its temporal delimiter and any sequence header. The all-key case loses a key and the other groups lose an inter picture. Decode the remaining 29 packets from the beginning with both decoders. Reject differences between their uncropped outputs. Use decoded picture 8 again for display at tick 9. At tick 10 the display consumes the prediction reconstructed from the next received packet. This keeps temporary display concealment separate from decoder reference state.

`recovery_frame` is the first tick from 10 for which every remaining decoded picture matches the intact stream byte-for-byte, including padding. A one-frame coincidence followed by a mismatch does not qualify. `observed_ticks` runs from the lost tick through the tick immediately before recovery. `recovery_ms` equals this duration times 1000/30, with a minimum of one display tick. If the final picture still differs, `censored` is 1, the recovery index and duration are empty, and `observed_ticks` is 21. The 700 ms observation window then gives a lower bound. Conditional median recovery times exclude censored trials.

`full_match` covers the coded surface. `visible_match` includes all three visible planes. The luma mean absolute error, `mae_y`, compares the visible 8-bit luma of the displayed picture with the intact decode of the same encoding. `held_mae_y` describes tick 9. `post_loss_mae_y` averages ticks 10 through 29, including any recovered ticks. `changed_frames` and `visible_changed_frames` count all 30 display ticks, including the hold if it differs.

## Reproduction

From `fpv800`, after capture, use the camera Python environment with its matching FFmpeg and the D reference checker.

```bash
py="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
env OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 "$py" -B D/keys/verify.py -j 2
env OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 "$py" -B D/keys/controls.py
```

The command writes [verification receipts](verification.json), [header records](headers.csv), [per-clip measures](clips.csv), [display timeline](recovery.csv), [group summaries](summary.json) and the [cut comparison](cut.json). The group summaries use the same 16 files for all key schedules. The prerecorded camera is reported separately. The two 90-picture streams receive the same syntax, reference and restart checks, with no loss replay.

The [14 negative controls](controls.json) alter parsed syntax, a packet delimiter, host records with recomputed trace hashes, a LAST check and the final padding byte of a reference suffix. All mutations were rejected. The controls operate on temporary copies or in-memory data.
