# Flight receiver screen

## Fixed choice

At native 854×480 after cropping, feed the decoded frame to two independent filters. Show the deblocked, enhanced luma and deblocked chroma to the pilot and detector. For tracking use a small local reduction in high-frequency contrast, without deblocking. Neither path changes the encoded bytes, the decoder reference or the encoder's prediction data. [settings.py](settings.py) fixes both parameter sets across sources and architectures.

From the fpv800 directory, application use with the existing AVX-512 library is straightforward.

```python
from again.terra.receiver import Filter
from improve.terra.settings import PARAMS, TRACK

display = Filter(params=PARAMS)
tracking = Filter(params=TRACK)
picture = display.apply(decoded_854x480_i420)
tracker_input = tracking.apply(decoded_854x480_i420)
```

Both outputs borrow memory until the next call on that instance. The display filter spreads a tapered correction over four luma samples per side of a 16-pixel boundary. It uses discontinuity threshold 34 and slope compensation 6. A 3×3 local correction then adds 12/16 of the difference from the box mean, limited to ±20 levels. The chroma path is unchanged. The tracking path subtracts 6/16 of the local luma difference, limited to ±10. [oracle.py](oracle.py) checked both paths against independent integer arithmetic over 24,595,200 bytes.

## Selection

All tuning used FPGA F capture prefixes from the continuous edition of Bando and Freestyle Peak with gain 1, price 5, AQ 15, edge conditioning and visible allocation mode 6. No frame ≥270 entered this screen. The [41 configurations](screen.csv) use 11 frames per window starting at ticks 9, 78, 147 and 216, with guard pictures at both ends for VMAF motion context. The source is the original unmodified 1080p image, compared with bicubic enlargement. This is a small paired sample without a deadline model.

Among settings with equal or better mean VMAF NEG and SSIM than the previous receiver, the highest mean VMAF rose by **0.649**, NEG by 0.030 and SSIM by 0.00046. This screen includes the previous receiver, unfiltered copy, deblock alone and boosts of 4, 8, 12 and 16. Boost 12 alone gained 0.397 VMAF over the former boost 8 but cost 0.037 NEG and 0.00441 SSIM. Broadening deblocking and tuning the slope correction helped preserve SSIM. The selected candidate can still reduce PSNR and SSIM on individual sources.

[Tracking selection](tracking.csv) uses 24 non-overlapping, 11-tick windows in the same 270-picture prefixes per clip. It counts source trajectories that matched throughout the ten forward steps under the existing four-pixel tolerance. Across both flights the F branch preserved 183 of 4,891 source tracks, versus 171 for raw and 154 for the previous display. The same-input H replay preserved 182 versus 169 and 152. Most matches came from Freestyle Peak. H uses matching source content and its counts cannot be pooled as independent footage. The full benchmark's distinct ten-window sampling should be used for final reporting.

See [paired confirmations](confirmation.csv) for elapsed-time replay of captured H prefixes and a 90-picture F scene 03 smoke check. The H confirmation on both complete 270-tick prefixes averaged 27.202 VMAF for copy, 29.040 for the previous filter, and 29.880 for the selected filter. Compared with the previous filter, NEG improved 0.054 and SSIM improved 0.00109 while luma PSNR fell 0.203 dB. The selected display's p95 processing cost was 0.496 ms on Bando and 0.454 ms on Freestyle Peak. The new tracking branch cost 0.230 and 0.236 ms respectively. All 540 ticks were fresh even with another five milliseconds charged. This confirms operation on the same training footage. Full recordings and reserved sections are separate evaluations. [LPDDR4 CDEF](CDEF.md) is a separate design and schedule study.

## Paired application

Run the original source scoring step first. Then use the same trial and decoded bitstream before retiring temporary media.

```bash
source again/terra/env.sh
"$py" -B improve/terra/score.py "$trial" --output "$dest" --tasks
```

The optional `--control` switch adds the previous receiver on the same packets. Without it, `full` and `holdout` retain the prior `original`, `copy` and `filter` schema. With `--tasks`, `track` reports independent tracking measurements, `filter.tasks` keeps the unmodified display results, and `split_tasks` combines tracking from `track` with detector and OCR counts from `filter`. The aggregate is defined in advance for every clip. `holdout` starts at tick 540 for complete files only.

Each decoder output enters separate service queues. Every path pays its own measured native processing time. The benchmark rotates call order and simulates independent branches with sufficient CPU capacity. It does not measure simultaneous execution, decoding, enlargement, inference or display scanout. The output includes packet timings in `elapsed_ns`, differences from original selections in `display_changes`, counts with an additional 5 ms in `late_plus5` and file identities relative to fpv800. Source frame hold and startup blanks follow the existing 50 ms policy.

When the measured identity queue gives **exactly** the original display schedule, the fast path reuses recorded VMAF, NEG and SSIM at the same ticks. It measures identity PSNR for each frame via libvmaf with models disabled. A changed schedule forces full re-scoring of the identity path. Use `--verify` to force that recheck in all cases. [check_fast.py](check_fast.py) compared the reduced PSNR feature against full-feature output and injected two changes in selected display indices for the fallback test.

## Reproduction

Run in a clean analysis directory at this path. The existing evidence is compact, and scripts reject replacement of captures or scored outputs. Individual FPGA runs can differ due to scheduling. The hashes in each result identify which streams were compared. Prefix tests require temporary bench streams, which the parent runner deletes after scoring.

```bash
cd improve/terra
source local.sh
rx_python sweep.py "$tuneF"/{01,02} --out training
rx_python refine.py "$tuneF"/{01,02}
rx_python balance.py "$tuneF"/{01,02}
rx_python summarize.py training refined balance
rx_python tracks.py "$tuneF"/{01,02} "$tuneH"/{01,02}
rx_python oracle.py
rx_python check_fast.py "$tuneF/01"
rx_python score.py "$tuneF/03" --output confirm/F03.json --tasks --control
for i in 01 02
do
  rx_python score.py "$tuneH/$i" --output "confirm/H$i.json" --tasks --control
done
rx_python ring.py "$tuneH"/{01,02}
rx_python budget.py "$tuneH"
rx_python verify.py
```

After media retirement `verify.py` only needs the compact measurements and unchanged implementation files. `budget.py` can also run against the retained H trace CSVs without a path argument.
