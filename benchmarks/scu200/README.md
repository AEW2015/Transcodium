# SCU200 native evidence

[Output quality baseline](quality-baselines.json) records the Geto Boat diagnostic, two software AV1 controls, and the separate scaler comparison. It pins the payload and reference hashes, bitrate calculation, model and tool versions, and per-plane metrics. [Branch quality requirements](../../docs/scu200-hardware-demo-plan.md#output-quality-gates)

[Multi-stream capture data](multistream-captures.json) reports actual ProRes-to-AV1 hardware jobs at 2×60 and 4×30 fps. Each capture records the programmed image, checked byte count, separately stock-decoded picture count, and paced deadline results. `max_release_to_completion_ms` runs from the scheduled job release through receipt of the paired DMA completion. Verification paths are relative to the lab's `work/transcode-demo/` directory. [Replay recipes and workload details](../../docs/scu200-streaming-prores.md)

[Native capture data](native-captures.json) contains selected fields from eight physical bench runs. All inputs are 3840×2160. AV1 output is 1920×1080. The JSON retains the original measurement precision and source filenames relative to the lab's `work/transcode-demo/` directory.

- `verification.result` measures functional verification, with stock AV1 decoders listed in `verification.decoders`.
- `cadence_result` reports the historical run's pacing verdict. Grain verifies exact output and fails the 30 FPS cadence gate.
- `paced.output_fps` uses the full completion span. `paced.steady_output_fps` excludes the declared warm-up. `steady_backlog_growth_ms` tracks the change in completion phase through steady state.
- `missed_next_frame_deadlines` counts pictures with completion beyond one input frame interval. Pipeline overlap can sustain 30 FPS even when individual jobs exceed that latency.
- `paced.bytes` counts checked AV1 bytes. Output hashes are present where the original capture records them. The input hashes and loop counts describe the actual test workload where available.

The Boat footage source is Netflix’s El Fuente under CC BY 4.0. The native HEVC playlist uses a small initial range of that UHD source, and the benchmark records reflect the encoded fixture rather than the full film. [Netflix Open Content](https://opencontent.netflix.com/)

## Lab source map

Paths are relative to the existing SCU200 lab workspace. They identify the originals behind the published summaries. [Build and qualification inventory](../../boards/scu200/README.md)

| Evidence | Lab path |
| --- | --- |
| Current baseline, timeline and decisions | `NEXT_DEMO_PLAN.md`, `M2_TRANSCODER_PLAN.md`, `TRANSCODER_CAPABILITY_REPORT.md`, `TRANSCODER_FEATURES.md` |
| Platform and DMA | `microblazev-basic/README.md`, `pcie-gen4x4/`, `pcie-xdma-gen4x4/`, `pcie-lite-dma/README.md` |
| Encoder, scaler and codec experiments | `AV1_ENCODING_FEASIBILITY.md`, `av1-encode-sim/sizing/README.md`, `av1-encode-sim/pixel-encode/README.md`, `video-scale/README.md`, `hevc-decode/README.md`, `prores-decode/` |
| End-to-end RTL and native host | `transcode-demo/README.md`, `transcode-demo/host/README.md`, `transcode-demo/platform/QUEUED_NATIVE_ABI.md` |
| Synthetic PCIe demo | `work/transcode-demo/NATIVE_DEMO_REPORT.md` and `work/transcode-demo/platform/full-shell-recovery-queued-neutral16/` |
| Natural HEVC IDR route | `work/transcode-demo/platform/full-shell-natural-color-overnight-read32-group-incremental/` |
| HEVC IDR/skip-P routes | `work/transcode-demo/platform/full-shell-natural-color-overnight-skip-p-release16-luma-ingress/` and `work/transcode-demo/platform/full-shell-natural-color-overnight-skip-p-release32-luma-ingress/` |
| ProRes read16 and read32 | `work/transcode-demo/platform/prores-board-rebound-split-vlc-geometry-credit/` and `work/transcode-demo/platform/prores-board-rebound-split-vlc-geometry-credit-read32-postfull-incremental/release/` |
| ProRes timing-cut and burst history | `work/transcode-demo/overnight-2026-12-04/prores175-geto-deployment/EXTENDED_RESULTS.md` |
| ProRes reread experiment and routed image | `work/transcode-demo/overnight-2026-12-04/prores200-read-refill-ab/packet-store-ab/sim/packet-reread/README.md` and `work/transcode-demo/platform/prores-board-rebound-split-vlc-geometry-credit-read32-rx128-packet-store4-reread/release/` |
| q48 quality reference | `work/transcode-demo/overnight-2026-12-04/prores-q48-cpu-ffmpeg/first/results.json` |
