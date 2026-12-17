# SCU200 drone replay

[Pilot and Event profile reference](profiles/README.md) · [Drone 3 full flights with AV1 Event and AV2 Pilot](DRONE3.md) · [Drone 2 tuning, simulation and full-flight comparison](DRONE2.md)

[Drone bitrate and VMAF](DRONE.md) · [20-second baseline](RESULTS.md) · [Review notebook](../../../camera-drone-review.ipynb) · [Per-picture data](drone-frames.csv)

**Full clips on the SCU200** · [FPV tricks](hw/RESULTS.md#fpv-freestyle) · [Hardware results](hw/RESULTS.md) · [LPDDR5 hardware and setup](hw/README.md) · [Capture and playback notebook](../../../camera-drone-lpddr.ipynb)

The dedicated `yuy8` image feeds the dual AV1 and AV2 encoders from rolling LPDDR5 slots over PCIe. The on-chip encoder references are independent of the playback and diagnostic buffers. The camera image remains separate.

## Earlier RTL simulations

The following study uses a SystemVerilog AXI reader and a simulated DDR image with short clips.

The review notebook defaults to **five one-second drone samples** with the AV1 key AC cutoff at 96 and adaptive AV2 Q128. Choose `profile = 104` for the higher quality variant or `profile = None` to see the **five four-second cam8 detail baselines**. Run the notebook in the camera directory after generating the review folder for video playback. The checked-in frame tables work without the videos. The H.264 MP4s are viewing copies of the paired decodes. The charts and scores describe the native streams.

The five matched one-second tests averaged **17.75 Mb/s and 84.42 VMAF** with adaptive Q128. The existing AV2 profile averaged **25.51 Mb/s and 54.20 VMAF** and existing AV1 averaged **23.38 Mb/s and 82.82 VMAF**. Q104 reached 89.80 VMAF at 25.90 Mb/s. Neither variant met the quality threshold across all five tests. Q128 encoded every mountain and town picture as a key, making the next priority a more compact reference for textured scenes.

## What to compare

Use [drone30.csv](drone30.csv) to compare the first 30 frames of each scene. The control is independently decoded and rescored at the same 30-frame boundary, since the final VMAF motion feature can depend on the next picture. Each test starts on a keyframe. The data include the number of keys, mean native rate, largest packet, mean and minimum VMAF, and frame count strictly above 90. Rates count the codec packets including their headers and exclude IVF, raw samples, DMA framing and previews. AVM v1.0.0 and FFmpeg/libdav1d decode the 1920 × 1080 visible pictures for libvmaf vmaf_v0.6.1.

The original detail profile can spend all 32 KiB of its AV2 exception store before reaching the lower rows of a textured key. Later large transform coefficients then collapse to ±1. [The capacity experiment](spill.csv) changes only that store to 256 KiB for six frames. This isolates the effect but also increases the number of bits sent. It is a simulation diagnostic.

The drone build keeps 32 KiB and emits the selected levels throughout the picture. If the stored anchor would differ from the emitted levels, the next picture must be a key. This protects the prediction loop at the expense of repeated keys on detailed views. The AV1 test drops weak key AC values before reconstruction and storage. Baseline AV1 already forces a new key if its 88 KiB compressed anchor overflows.

The [short sweep](sweep6.csv) compares pruned Q80 and Q104/Q128 keys using frozen probabilities. Inter pictures remain Q128. The adaptive run updates context probabilities within each tile, using separate intra Y/U skip contexts. It retains frozen lengths for refresh feedback. The Q128 comparison checks identical decoded bytes and key schedules across the two entropy modes. The host supplies the matching headers through a process-local override bound to the simulation binary and configuration. Do not use the experimental headers with a camera stream.

These are in-sample tests of fixed configurations. Texture, contrast and apparent motion change together. Four seconds per baseline and one second per tuning run cannot establish sustained rate control or general performance across flights.

## Footage and preparation

| Source and credit | Source format | Four-second windows at 30 fps | Motion in 1080p pixels/frame |
|---|---|---|---|
| [Rocky Mountains](https://commons.wikimedia.org/wiki/File:Flying_the_Rocky_Mountains-_Stunning_FPV_Drone_Footage.webm) by [EagleView](https://www.youtube.com/watch?v=Fp9exzKItgY), [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) | 1080p, 59 fps | 40.0 s and 49.0 s | 4.23 and 15.20 |
| [Washington coast](https://commons.wikimedia.org/wiki/File:Cinematic_FPV_Flight_on_Washington_Coast_-_4K.webm) by [Holler FPV](https://www.youtube.com/watch?v=RuRq5ZeLp94), [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) | 2160p, 23.976 fps | 89.5 s and 32.5 s | 5.60 and 13.50 |
| [Calvillo](https://commons.wikimedia.org/wiki/File:Vista_a%C3%A9rea_de_Calvillo_en_movimiento_hacia_el_sur_rumbo_al_Templo_de_Guadalupe.webm) by Luisalvaz, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 1080p, 29.97 fps | 3.0 s | 0.33 |

Both FPV publishers explicitly mark their recordings for Creative Commons Attribution reuse. Commons lists version 3.0 and flags its own volunteer review as pending. Calvillo is an author upload. The tests trim, resample, crop padding, scale and re-encode silent excerpts. Previews add metrics and credits. [clips.json](clips.json) includes source and license URLs, original titles, timestamps and SHA-256 digests. No source media is committed.

Window selection precedes encoding. OpenCV DIS ultrafast measures optical flow on 320 × 180 grayscale images. The indicator is the mean of 119 spatial median displacements, scaled by six. The search advances 15 frames, avoids both ends and rejects likely cuts, fades and frozen sections. This estimates apparent image movement. Aircraft speed is unknown. Both coast windows include 24 adjacent duplicates after rate conversion. The references are decoded public files, so source compression remains in both sides of the comparison. Calvillo has unspecified matrix metadata. The tests score luma directly without a color-space round trip.

## Reproduce

Use the repository with Git history including the detail and adaptive commits. Run from `boards/scu200/source/camera/imx477` with Python 3.11+, NumPy, OpenCV, FFmpeg with libdav1d and libx264, the vmaf CLI and the repository's checksum-pinned AVM v1.0.0 build. The original run used Verilator 5.020 and the installed SCU200 environment. Reserve at least 12 GiB of working storage. The build directories must be new.

```bash
P=ports/dual/playback
D="$PWD/build/ddr-playback"
export SCU200_AV1_FIXED_ASSETS="$PWD/build/dual-assets"
# Generate these first with ports/assets.sh if the Q80 assets are absent.
bash "$P/sim/stage.sh" "$D/detail"
bash "$P/tests/test.sh"
bash "$P/sim/build_all.sh" "$D"
bash "$P/run_study.sh" "$D"
```

If Verilator lives in the SCU200 container, substitute these two commands for the standalone tests and build. Keep the Python scoring step on the host.

```bash
export FPGA_OUTPUT="$PWD"
runner="$HOME/amd-docker/scu200/run.sh"
"$runner" scu200 bash ports/dual/playback/tests/test.sh
"$runner" scu200 bash ports/dual/playback/sim/build_all.sh build/ddr-playback
```

The study driver skips finished scenes with results. Use separate output directories for changed builds. For a single window use `bash "$P/run_clip.sh" coast-fast "$D/source" "$D/benchmark" "$D/checked/fresh/sim"` after fetching the inputs. The reference preparation uses FFmpeg's timestamp order, limited-range I420 and Lanczos scaling. Both input hashes are checked before reporting. The original run used FFmpeg n9.0.2-17-g2a571b6068 and OpenCV 5.1.0. To repeat motion selection on one recording, run the following.

```bash
ffmpeg -v error -threads 4 -i "$D/source/rockies.webm" -an -filter_threads 2 \
    -vf 'fps=30,scale=320:180:flags=area,format=gray' -threads 1 -f rawvideo "$D/rockies.luma"
python3 "$P/motion.py" "$D/rockies.luma" --frames 120
```

## Playback and scope

The top in [cam8_ddr.sv](rtl/cam8_ddr.sv) takes one single-beat request per picture after calibration. Hold the slot count constant from 1 through 256. Each slot contains 4,147,200 bytes of packed Y0 Cb Y1 Cr with the chroma row duplicated. The planarizer restores the exact padded I420 reference and feeds the paired encoders. The [AXI reader](rtl/cam8_playback.sv) uses a single outstanding 16-beat burst, a 256-bit bus and a 512-entry prefetch FIFO. Its 16,384-clock startup and the 4,096-word downstream FIFO allow the reader to pause without dropping the pending word. The initial fixed-cadence camera model exhausted its 32,768-word FIFO on both Rockies windows and Calvillo. The DDR test cannot establish uninterrupted live-camera operation for those scenes.

The simulator checks every AXI address, beat, row boundary, paired raw byte, packet counter and deadline. It models deterministic 12–36 clock read response delay and randomized bus stalls. The diagnostic sink stays ready. The behavioral first-word fall-through queue omits vendor reset and empty-flag pipeline delays. At 187.5 MHz, each frame has 6,250,000 clocks. The accelerated run skips idle time only after an accepted pair footer. Set `CAM8_FULL_CLOCKS=1` to run every idle clock. Both modes reproduced the same three archived J31 frames, native packets and timing fields. The standalone reader also passed four frame transfers including prolonged stalls and six fault tests.

Timing starts at request acceptance. In timings.csv add first_planar to first_byte, last_byte, first_payload or pair_done to obtain request-relative cycles. The first entropy byte is internal. A compressed CPR8 payload waits for a complete 128-byte record or the tile end. Pair retirement includes the diagnostic raw stream. Camera capture, PCIe, host processing, DDR upload and display are excluded.

Vivado 2026.2 synthesized the baseline reader and dual encoders out of context on xcsu200p-sbva1024-2-e. [synth.tcl](sim/synth.tcl) takes the staged detail directory as its sole argument from an empty work directory. No board route or hardware measurement is claimed. The baseline used well-formed requests. A subsequent guard rejects a missing request_last before the read starts. The six-frame control regression exercises that guard and compares both streams against the baseline.

The hardware design uses the queued DMA transport instead of this standalone AXI reader. The simulation uses the 1 GiB window starting at 0x80000000. A four-second test occupies 497,664,000 bytes and reads 124.416 MB/s at 30 fps. Do not assume that address window is free on a live board. No board state is changed by these scripts.

### Recovery of the recorded run

The original fast Rockies simulation was interrupted after 105 verified pictures. [join_replay.py](join_replay.py) uses a second replay of source frames 70–119, including 35 overlapping pictures. Before joining, it requires byte-identical AV1 and AV2 packets for frames 100–104, matching codec and diagnostic timing, and a simultaneous keyframe at index 104. The randomized AXI request and read completion instants can differ between runs. The 120-frame result uses the first run through frame 103 and the repeat from frame 104. It retains segment-local timestamps in the capture metadata. Both resulting IVF streams are decoded continuously and scored from the beginning. The 30-frame tuning comparison uses only the uninterrupted first segment.
