# Full drone clip source

Run from `ports/dual/playback` using the camera notebook environment with Python 3.11+, NumPy and FFmpeg on PATH. The verified run used Python 3.14.4 and FFmpeg n9.0.2-17-g2a571b6068-20260930. The source links, credits, licenses and download hashes are in [clips.json](../../clips.json).

```sh
python3 fetch.py ../../../build/ddr-playback/source
python3 hw/media/full_clips.py
python3 hw/media/full_clips.py --pairs
python3 hw/media/full_clips.py --benchmark
(cd hw && python3 -m unittest media.test_full_clips)
```

The first command checks existing WebM files and fetches missing ones. For another cache location pass the same path to `fetch.py` and `full_clips.py --directory PATH`. Running without a mode verifies the entire 30 fps conversion, first and last YUYV frames and all five 120-frame RTL input windows. [full_clips.json](full_clips.json) records frame counts and SHA-256 hashes of each concatenated layout. A decoder or scaler change may affect the hashes.

## Feed the uploader

With `hw` on the Python import path, use `iter_frames("coast")` for packed YUYV alone or `iter_pairs("coast")` for matching `(reference_i420, packed_yuyv)` bytes. `iter_pairs(..., padded=False)` selects the visible 1080-line reference. Use `FRAME_COUNTS[name]` for the number of frames. Clip names are `coast`, `rockies` and `calvillo`. Both functions accept a `directory` keyword.

The source resamples timestamps at 30 Hz before scaling, using the same limited-range Lanczos conversion as [prepare.py](../../prepare.py) with no trim or seek. This preserves the entire duration at the chosen cadence. A 59 fps input loses temporal samples while a 23.976 fps input repeats some frames. Each iteration produces independent immutable buffers. Limit outstanding frames to available upload and reference slots and recycle a slot only after its consumer releases it. Exhaust the iterator so FFmpeg exit status, EOF and whole-stream hashes are checked. A partial iteration cannot verify the tail.

For a binary pipe, `python3 hw/media/full_clips.py --stream coast` emits headerless YUYV to stdout and timing to stderr. Check the producer's exit status. `--layout i420` gives 3,110,400 visible bytes, `--layout padded` gives 3,133,440 bytes with neutral 1088-line borders, and the default `--layout yuyv` gives 4,147,200 bytes in Y0 Cb Y1 Cr order with vertically repeated chroma. No decoded clip files are needed.

## Host checks on 2026-12-16

| Clip | Frames | Duration at 30 Hz | Packed bytes | YUYV fps | Paired fps | Largest paired gap after startup |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Calvillo | 1,234 | 41.133 s | 5,117,644,800 | 233.82 | 132.89 | 10.43 ms |
| Rockies | 3,100 | 103.333 s | 12,856,320,000 | 229.18 | 176.24 | 8.99 ms |
| Coast | 3,098 | 103.267 s | 12,848,025,600 | 132.66 | 133.44 | 24.41 ms |

The paired run took 105–239 ms to emit the first frame of each clip. All later gaps were under 33.33 ms. Timings include reading and hashing the compressed file, decoding, scaling, packing and hashing the selected outputs. They exclude upload, hardware processing, readback, codec decoding and VMAF.

At 30 Hz a packed feeder must sustain 124.416 MB/s of payload in each direction through the memory controller, one write and one read per frame. Even the shortest clip exceeds 4 GiB packed. The hardware uses two rolling 4 MiB input slots and two 4 MiB results, refilled over PCIe. The 256-frame preload limit belongs to the earlier simulation reader. The host checks measure available input throughput only.
