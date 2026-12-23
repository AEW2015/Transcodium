# Native 480p30 at 784 kb/s payload

## Question

Can the on-chip and LPDDR4 versions keep the visual gains of eleven-position motion search while leaving 2% of an 800 kb/s link for overhead? This is a sensitivity test using an assumed payload share. No radio or downstream display latency is inferred. The 800 kb/s study in `improve/` retains its original data and assumptions.

## Procedure

1. Use the same 16 continuous clips. Prepare 854 × 480 I420 before the FPGA. Compare with the unfiltered 1920 × 1080 sources. Run 30 Hz on the scheduled presentation clock. Decode with two independent AV1 decoders and verify each hardware LAST check. All in-run video is temporary.
2. Run the existing eleven-position F and H images with a 98,000-byte sliding second and 98 bytes/ms serialization. Test refresh every 45, 60 and 90 pictures with automatic cuts, using the existing edge treatment and a new motion-aware treatment. At a 60-picture cadence also try adding two or four to edge boost. Use the first 270 frames of each flight. Reverse the order for H. If the existing packet sizes stall admission, use scores before deadline holding to compare coding quality and report the deadline impact separately.
3. For both new FPGA designs leave Q160, gain one, motion price five, the center weights and the 7163 adaptive quantization mode selector unchanged. Change the FPGA tile threshold from 3269 to 3186 bytes. Reduce the outer step for AQ 15 from 4894 to 4547, and for fallback AQ 9 from 6023 to 5728. The whole-picture goal is 3250 bytes including AV1 headers. Count excursions separately. A tile threshold does not truncate an AV1 packet. Check the rolling 30-picture sum as well as the actual partial and whole admissions.
4. Repeat equivalent content and cadence on both stores. Select a common host policy using only training footage, considering VMAF, VMAF NEG, SSIM, tracking and repair interval. Compare fixed and region-adaptive deblocking on the same packets, with separate queues using measured service time. Seed Lucas–Kanade with an estimated global transform and compare to the unassisted tracker under identical tolerance. Measure the added tracking time separately.
5. Primary quality is the unweighted average of Bando and Freestyle Peak from frame 540 onward. These are reserved segments on familiar clips. The suite also reports all complete files. For tracking, detection and OCR use the ten predefined windows per clip. Compare against the same algorithms on original pictures. The deadline defines the input to those tasks and excludes inference. The trial targets are 23 filtered flight VMAF, 0.690 filtered flight SSIM, p95 below 42 ms on both complete flights and zero misses at 50 ms with the display filter. Report pre-filter performance and misses on all 16 recordings separately. Do not pool a camera run with recordings.

## Additions during testing

The eight training profiles were also run on each revised bitstream. The sender choice was recorded in [selection.md](results/selection.md) before either complete revised run. The revised LPDDR4 screen was still pending at selection time.

After seeing the first revised on-chip result, we added exploratory full flights to check the effects of the FPGA budget, cadence and sharpening. Each extra session runs 90a, 45a, 60a and 60d with the same net budget. The LPDDR4 order is reversed. These diagnostic clips overlap the main study. They cannot establish new held-out gains. Late bursts are retained regardless of concurrent CPU load.
