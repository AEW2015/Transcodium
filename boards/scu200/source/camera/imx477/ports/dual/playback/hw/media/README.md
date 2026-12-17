# Full drone clip source

Run from `ports/dual/playback` using the camera notebook environment with Python 3.11+, NumPy and FFmpeg on PATH. The verified run used Python 3.14.4 and FFmpeg n9.0.2-17-g2a571b6068-20260930. The source links, credits, licenses and download hashes are in [clips.json](../../clips.json).

```sh
python3 fetch.py ../../../build/ddr-playback/source
python3 hw/media/full_clips.py
python3 hw/media/full_clips.py --pairs
python3 hw/media/full_clips.py --benchmark
(cd hw && python3 -m unittest media.test_full_clips)
```

The first command checks existing WebM and MP4 files and fetches missing ones. For another cache location pass the same path to `fetch.py` and `full_clips.py --directory PATH`. Running without a mode verifies the entire 30 fps conversion, first and last YUYV frames and all ten 120-frame windows. [full_clips.json](full_clips.json) records frame counts and SHA-256 hashes of each concatenated layout. A decoder or scaler change may affect the hashes.

## Feed the uploader

With `hw` on the Python import path, use `iter_frames("coast")` for packed YUYV alone or `iter_pairs("coast")` for matching `(reference_i420, packed_yuyv)` bytes. `iter_pairs(..., padded=False)` selects the visible 1080-line reference. Use `FRAME_COUNTS[name]` for the number of frames. Clip names are `freestyle`, `coast`, `rockies` and `calvillo`. Both functions accept a `directory` keyword.

The source resamples timestamps at 30 Hz before scaling, using the same limited-range Lanczos conversion as [prepare.py](../../prepare.py) with no trim or seek. This preserves the entire duration at the chosen cadence. A 59 fps input loses temporal samples while a 23.976 fps input repeats some frames. Each iteration produces independent immutable buffers. Limit outstanding frames to available upload and reference slots and recycle a slot only after its consumer releases it. Exhaust the iterator so FFmpeg exit status, EOF and whole-stream hashes are checked. A partial iteration cannot verify the tail.

For a binary pipe, `python3 hw/media/full_clips.py --stream coast` emits headerless YUYV to stdout and timing to stderr. Check the producer's exit status. `--layout i420` gives 3,110,400 visible bytes, `--layout padded` gives 3,133,440 bytes with neutral 1088-line borders, and the default `--layout yuyv` gives 4,147,200 bytes in Y0 Cb Y1 Cr order with vertically repeated chroma. No decoded clip files are needed.

## FPV freestyle

[Stickbro](https://tube.tchncs.de/accounts/stickbro) published [FREESTYLE BOOT CAMP 101 - Challenge 2](https://tube.tchncs.de/videos/watch/465a43ca-bef4-49a7-9f42-f22326f03d3a) on 20 September 2024. The [PeerTube record](https://tube.tchncs.de/api/v1/videos/465a43ca-bef4-49a7-9f42-f22326f03d3a) enables downloads and specifies [licence 1](https://raw.githubusercontent.com/Chocobozzz/PeerTube/develop/packages/models/src/videos/video-licence.enum.ts), [CC BY](https://creativecommons.org/licenses/by/). The video licence has no version in that record. The separate soundtrack credit specifies 4.0. All test outputs omit audio.

The original 1920 × 1080 MP4 is 25 fps. The test retains titles, edits and overlays and resamples the timestamps to 1,271 frames at 30 fps. The output contains 217 pictures identical to the preceding picture, including repeats from cadence conversion. Preview copies scale and combine the two decodes, add measurements and credit the pilot.

The five four-second sections follow the pilot’s maneuver labels. They were chosen before encoding. Rapid turns change exposure enough to trip the original automatic cut filter. For this clip the windows are manually positioned and the displacement uses the same optical-flow calculation as the earlier study. The last window includes an edit. To recreate the motion series from the playback directory, run the following with an unused luma output path.

```bash
src=../../../build/ddr-playback/source
ffmpeg -nostdin -v error -xerror -threads 4 -i "$src/freestyle.mp4" -an \
    -filter_threads 2 -vf fps=30,scale=320:180:flags=area,format=gray \
    -threads 1 -f rawvideo "$src/freestyle.luma"
python3 motion.py "$src/freestyle.luma"
```

For each selected start in [clips.json](../../clips.json), average 119 consecutive values of `flow_px` in `freestyle.motion.csv`, beginning at that zero-based offset. The five freestyle entries carry `hardware_only` so that the original simulation comparison still checks exactly its five archived fixtures.

## Original three host checks on 2026-12-16

| Clip | Frames | Duration at 30 Hz | Packed bytes | YUYV fps | Paired fps | Largest paired gap after startup |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Calvillo | 1,234 | 41.133 s | 5,117,644,800 | 233.82 | 132.89 | 10.43 ms |
| Rockies | 3,100 | 103.333 s | 12,856,320,000 | 229.18 | 176.24 | 8.99 ms |
| Coast | 3,098 | 103.267 s | 12,848,025,600 | 132.66 | 133.44 | 24.41 ms |

The paired run took 105–239 ms to emit the first frame of each clip. All later gaps were under 33.33 ms. Timings include reading and hashing the compressed file, decoding, scaling, packing and hashing the selected outputs. They exclude upload, hardware processing, readback, codec decoding and VMAF.

At 30 Hz a packed feeder must sustain 124.416 MB/s of payload in each direction through the memory controller, one write and one read per frame. Even the shortest clip exceeds 4 GiB packed. The hardware uses two rolling 4 MiB input slots and two 4 MiB results, refilled over PCIe. The 256-frame preload limit belongs to the earlier simulation reader. The host checks measure available input throughput only.
