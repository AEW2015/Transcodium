# HawkEye hardware replay evidence

[FPGA resource utilization by route and resolution](utilization.md) · [Source and reproducible test entry points](../../loadouts/hawkeye/tests/README.md)

## ProRes to AV1 BAR0 diagnostic

On December 6, 2026, a Gidel HawkEye PCB 5B23 with Arria 10 GX `10AX048E4F29E3SG` accepted six progressive 3840×2160 10-bit 4:2:2 ProRes 422 Standard camera packets and returned 11,676 exact AV1 bytes. The flat, two-worker image ran one stream through DDR4 Bank A and native PCIe Gen3 ×8 BAR0. The host checked the running persona, generation, completion tags and timestamps. The matched six-picture 1920×1080 I420 stream decoded to the same SHA-256 with dav1d and libaom. The fixture hashes identify the lab input without redistributing its camera media. [Per-picture capture and timing data](physical-bar0.json)

| Physical timing boundary | Six-picture range |
| --- | ---: |
| Host upload and descriptor staging | 572.327–575.603 ms |
| Descriptor submission to fenced output status | 27.597–27.668 ms |
| Output fetch and buffer release | 1.128–1.159 ms |

The clocks were configured for 125 MHz codec and 200 MHz DDR user logic. Quartus Prime Pro 26.3 build 114 fit 44,256 of 183,590 ALMs, 160 of 1,431 RAM blocks and 66 of 1,368 DSP blocks. TimeQuest reported a same-clock codec setup miss of 1.076 ns and a Bank A user-clock setup miss of 2.168 ns. The diagnostic confirms exact function on this board and fixture. Timing sign-off, sustained cadence, bulk DMA and the two-persona PR replay remain separate gates. Both SFP+ ports passed the integrated 50-sample link check. [Development roadmap](../../docs/roadmap.md#arria-10-hawkeye)

## Timing-fix replay

A second image registers the ProRes cache-miss calculation, the native DDR command and return boundaries, and the write verification result. It applies the explicit CDC bounds to the asynchronous Bank A crossings. The same six camera pictures again returned all 11,676 expected AV1 bytes through BAR0. Submit-to-fence time was 27.720–27.781 ms. [Per-picture comparison](physical-bar0.json)

| Same-clock setup slack | First image | Timing-fix image |
| --- | ---: | ---: |
| Codec, 125 MHz | −1.076 ns | −0.858 ns |
| DDR Bank A user, 200 MHz | −2.168 ns | −1.066 ns |
| DDR Bank B user, 200 MHz | −1.572 ns | −0.114 ns |

The timing-fix image used 43,558 ALMs, 159 RAM blocks and 66 DSP blocks. Its remaining setup violations include the packet-cache response path, the Bank A read-window command check, and −0.027 ns on the PCIe core clock. The codec hold slack was +0.015 ns.

## Decoded output quality

The source-relative measurements cover all **nine 1440p routes**, the **seven 1080p routes with successful diagnostic output**, and both native UHD AV1 routes. The reconstruction SHA-256 for each case matches its physical capture receipt. References use the source pictures normalized to the encoder's raster and pixel format. Rates below use the stated playback cadence and the elementary bytes of the scored group.

| Route | Output | Pictures | Luma PSNR | Mean SSIM | Mean VMAF | Elementary Mb/s |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| ProRes → AV1 | 1080p | 6 | 21.28 dB | 0.879 | 0.0 | 0.498 |
| HEVC → AV1 | 1080p | 24 | 20.50 dB | 0.918 | 47.9 | 0.441 |
| AVC I_PCM → AV1 | 1080p | 7 | 16.72 dB | 0.386 | 20.0 | 0.996 |
| ProRes → AV1 | 1440p | 6 | 21.45 dB | 0.902 | 0.0 | 0.604 |
| HEVC → AV1 | 1440p | 24 | 19.88 dB | 0.880 | 45.5 | 0.720 |
| AVC I_PCM → AV1 | 1440p | 6 | 15.86 dB | 0.035 | 34.9 | 0.671 |
| ProRes → AV1 | UHD | 6 | 21.42 dB | 0.921 | 0.0 | 0.756 |
| HEVC → AV1 | UHD | 24 | 24.70 dB | 0.975 | 70.6 | 1.195 |

All ten all-IDR AVC or HEVC I_PCM samples matched every normalized visible sample. Their PSNR is infinite on all three planes and SSIM is 1.000. The four 1080p PCM streams carry approximately **806 Mb/s at 32 fps**. The six 1440p PCM streams carry approximately **1,067 Mb/s at 24 fps**.

An Annex B audit tied all ten PCM captures to their original output bytes and also checked the two 1080p HEVC-input model oracles. AVC signals Constrained Baseline Level 6.2 at a fixed 30 fps. HEVC signals Main profile, High tier, Level 6.2 with a 30 Hz VUI timing basis and no POC-proportional timing. At 1080p32 the VCL NALs alone require **806.34 Mb/s**, and at 1440p24 they require **1,067.21 Mb/s**. Both exceed the 800 Mb/s VCL limit of the declared profiles and levels. Use these captures to measure exact reconstruction and transport throughput. Report compliant playback separately after validating stream timing and bitrate. [Annex B audit](pcm-annexb-cadence.json) · [AVC limits](https://www.itu.int/myworkspace/t-rec/item?number=H.264) · [HEVC limits](https://www.itu.int/rec/T-REC-H.265)

The independent AVC replay decoded the original bytes with FFmpeg and JM 19.0. Both engines matched all 48 pictures across six groups, including 42 pictures that match archived board captures. The HEVC board receipts record matching FFmpeg and libde265 reconstructions. [Decoder hashes and physical capture references](pcm-annexb-cadence.json)

AV1 uses the restricted DC-coefficient profile. The 1080p measurements use the 1080p VMAF model. The 1440p and UHD measurements use the 4K VMAF model, with both 1440p streams scaled to the same UHD viewing raster. PSNR and SSIM use the native raster. Use the sample hashes and exact picture counts to reproduce the per-frame results. [Metrics and physical receipt links](physical-output-quality-diagnostics.json) · [PR output-quality requirements](../../docs/hawkeye-hardware-demo-plan.md#output-quality-requirements)

The ProRes → AV1 V4 development replay also measured the six distinct 1080p high-detail synthetic pictures at the 40 Hz release schedule. Both stock decoders matched. Luma PSNR was **16.05 dB**, mean SSIM **0.284**, mean VMAF **6.34**, and fifth-percentile VMAF **2.24**, at **1.43 Mb/s** of elementary video. The model receipt includes per-picture metrics and the normalized pre-encoder reference hash. [ProRes high-detail model quality](prores-av1-1080-native-high-detail-model-quality.json)

For the original Blackmagic ProRes LT clip, the trace-driven lossy 1080p AV1 simulation emitted both tiles of all 60 pictures through the HawkEye range writer. Software provided symbols and headers. Both independent decoders agreed. Mean VMAF was **91.19**, fifth-percentile VMAF was **90.71**, bitrate was **12.31 Mb/s** and the maximum packet was **53,019 bytes**. A separate reconstruction-only simulation with the RTL predictor and transform loop gave **93.56** mean and **93.01** fifth-percentile VMAF on the same scaler capture. Both replays covered 2.002 seconds. [AV1 quality study](blackmagic-lt-1080-av1-quality-study.json) · [RTL reconstruction receipt](../../loadouts/hawkeye/transcoder/av1/quality/camera-closed-loop.json)

The Sony A7C camera test selected twelve distinct display pictures from the local 3840×2160 High Profile H.264 clip and normalized them to 1080p. The current P5 input parser rejected the unconverted CABAC access unit cleanly. The AVC I_PCM adaptation preserved every normalized sample, and the native RTL model matched all twelve restricted AV1 outputs and both stock decoder reconstructions at **31.994 modeled fps** on a 32 Hz release schedule. Worst release-to-retirement was **35.640 ms**, with zero 50 ms misses. The AV1 stream measured **22.15 dB** luma PSNR, **0.771** mean SSIM, **5.20** mean VMAF and **1.67** fifth-percentile VMAF at **0.750 Mb/s**. [Original input probe](../../loadouts/hawkeye/tests/p5-avc-ingress/README.md) · [Per-picture timing and quality](sony-a7c-avc-av1-1080-model-quality.json)

The current Blackmagic board-top model consumes the original 3840×2160 ProRes LT packets and scales them to 1920×1080 in RTL. The q118 AV1 path matched six camera outputs with dav1d and libaom at 31.907 modeled fps and 34.578 ms worst release-to-host. The standalone oracle for those scaler surfaces scored 91.91 mean VMAF and 90.91 p05 over 0.2002 seconds. The detailed Agilex 5 capture baseline measured 87.32 mean and 86.45 p05 over 10.010 seconds. Its rate-matched software AV1 result measured 96.55 mean and 96.30 p05 at 17.133 Mb/s, within 0.071% of the RTL rate. [Rate-matched libaom result](../../loadouts/hawkeye/transcoder/av1/mode/stripe_quality/held-out-q120-300-software-result.json) The 60-picture HEVC model matched every visible scaler sample with FFmpeg and libde265 at 32.004 modeled fps and 39.221 ms maximum latency. The restricted AV1 diagnostic image passed global and named routed timing on Arria 10 with +0.039 ns worst setup and +0.014 ns hold. The six distinct original Blackmagic packets passed the restricted AV1 three-second board smoke. HawkEye delivered 96 exact outputs at 31.990 fps with 35.219 ms maximum latency and zero 50 ms misses. Dav1d and libaom matched. The captured group measured VMAF 0.00 at 0.605 Mb/s. The full-duration, production-quality AV1 and HEVC hardware gates remain open. [Diagnostic routed timing](blackmagic-lt-p1-run-prefix-fit.json) [Board capture](physical-blackmagic-lt-av1-1080-diagnostic.json) [Diagnostic quality](physical-blackmagic-lt-av1-1080-diagnostic-quality.json) [q118 board-top and quality results](../../loadouts/hawkeye/transcoder/av1/mode/stripe_quality/p1-q118-profile-result.json) · [Detailed q120 baseline](../../loadouts/hawkeye/transcoder/av1/mode/stripe_quality/held-out-q120-300-result.json) · [HEVC model](../../loadouts/hawkeye/tests/prores-lt-functional/p4-address/capture-sixty-native-replay.json)

The native Sony decoder now matches the first complete original I picture, 8,674 consecutive P macroblocks and 7,952 consecutive B macroblocks in RTL. P and B both cross original VCL boundaries with a fresh CABAC context on the same RTL instance. An independent replay covers the complete third P slice from its own CABAC start through its original terminate bin, and another extends the third B slice through MB8913. [Complete third P slice](../../loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/p_inter_luma4_slice/sony-p-complete-third-slice.json) [Expanded third B slice](../../loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_intra_span/sony-b-intra-span.json) These are decoder correctness checks. The complete Sony display-order, scaler and encoder path still requires integration, cadence testing and hardware qualification. [Sony P restart replay](../../loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/p_slice_restart/sony-p-slice-restart.json) · [Sony B restart replay](../../loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_dispatch/sony-b-dispatch.json) · [Hardware acceptance plan](../../docs/hawkeye-hardware-demo-plan.md)

## Partial-reconfiguration artifacts

Quartus routed and assembled the four-worker ProRes base and separate ProRes and restricted HEVC implementations. It verified the two implementation images against the same static QDB, partition mask, static mask and base SRAM image. All three reported PR bitstream ID `0xF21D9776`. The worst integrated setup slack was approximately −7.41 ns. Timing closure and the on-board ProRes → HEVC → ProRes swap remain open. [Artifact hashes and routed timing](partial-reconfiguration.json)

An offline replay exercised ProRes → HEVC → ProRes across three generations and a separate failed-load rollback. It checked that the controller drained old work and released output leases before switching. The host verifier sealed the archived partial-image bytes and rejected altered base, interface, static QDB and image identities before invoking the test endpoint. [Offline controller and loader receipt](pr-aba-rtl.json) · [Image verification tools](../../loadouts/hawkeye/README.md#partial-image-verification)

The retimed two-worker common base assembled with **−1.240 ns setup**, **+0.015 ns hold** and **−1.082 ns recovery**. The worst setup path ran from a Bank B return tag to the write readback comparator. The worst recovery path entered the PR bridge’s reset synchronizer. Quartus ignored a vendor PCIe constraint for an optional SKP detection node that the generated configuration disables. [Retimed common base fit](pr-common-retimed-fit.json)

The next common base assembled and exported its static partition with **−0.702 ns setup**, **+0.015 ns hold** and **+0.712 ns recovery**. Worst setup moved to the Bank B read-return path between memory blocks. The Bank A EMIF PHY and PCIe application also have setup violations. [Third common base fit](pr-common-v3-fit.json)

Pipelining Bank B read returns reduced its total negative setup slack from **−169.297 ns to −38.218 ns**. The fourth base assembled and exported a fresh static QDB. The worst path still missed by **0.653 ns**, from the Bank B return memory to the host response error register. PCIe missed by **0.360 ns**, and codec setup missed by **0.153 ns**. Hold, recovery, removal and pulse-width checks passed. Live switching remains open. [Fourth common base fit](pr-common-v4-fit.json)

The fifth common base cleared the reported Bank A core and codec setup violations. Its remaining setup paths missed by **1.705 ns** from the Bank B address memory to the PHY byte enables, **0.440 ns** from the PCIe hard IP to the fabric TX-ready register, and **0.075 ns** into the Bank A PHY. Hold, recovery, removal and pulse-width checks passed. Its static QDB was exported and the base awaits timing closure before the on-board switches. [Fifth common base fit](pr-common-v5-fit.json)

The sixth source revision moves Bank B byte-lane selection into the admitted command, registers Bank A native commands, and directs fitter placement around the PCIe hard IP. The matched RTL test verified 82 native memory commands, 46 write responses, six read responses, and a masked upper-half error. The base and both persona source revisions passed whole-top lint. [Sixth common base source and checks](pr-common-v6-source-model.json)

The sixth base assembled and exported a static QDB. Bank B setup slack improved from **−1.705 to −1.584 ns** and its total negative slack fell from **−1,998.864 to −1,132.137 ns**. The PCIe user clock missed by **0.384 ns**, the PR bridge by **0.451 ns**, the codec clock by **0.121 ns**, and the Bank A core by **0.081 ns**. Hold, recovery, removal and pulse-width checks passed. The board playlist still requires timing closure. [Sixth common base routed checks](pr-common-v6-fit.json)

The seventh base kept Bank B calibration and used Bank A for application traffic. The routed codec clock had **+0.215 ns** setup slack, Bank A core **+0.293 ns**, and the PR bridge **+3.936 ns**. The PCIe user clock still missed setup by **0.250 ns**. Worst hold, recovery, removal and minimum pulse-width slack were positive. All 37 routed PR request bits used the intended setup-2 and hold-1 constraints, with minimum checked slack of **+18.005 ns** and **+0.746 ns** respectively. [Seventh common base routed checks](pr-common-v7-fit.json)

The eighth base closed the three direct PCIe hard-IP paths into the TX ready, link-up and RX bit 29 capture registers. Their worst setup slacks were **+0.257**, **+0.077** and **+0.190 ns**, respectively, with at least **+0.949 ns** hold slack. The routed PR constraint audit again covered all 37 request bits. The base still missed setup by **0.296 ns** on a separate PCIe hard-IP monitor path and **0.247 ns** in the ProRes row writer. Hold, recovery, removal and pulse-width checks passed. The fit exported a new static QDB and a second placement seed is queued. [Eighth common base routed checks and constraint audits](pr-common-v8-fit.json)

The seed 5 repeat passed DDR and codec setup, with **+0.186 ns** Bank A and **+0.019 ns** codec slack. The PCIe clock still missed setup by **0.222 ns**. Remaining paths include the hard-IP link signal, Gen3 receiver equalization state captures, TX ready and RX data. Hold, recovery, removal and pulse-width checks passed. The live common-base switches remain open. [Seed 5 routed and assembled base](pr-common-v8-seed-5-fit.json)

The ninth common source directs placement of three existing PCIe link-state capture registers. The ProRes → AV1 1080p, HEVC → AV1 1080p and HEVC → AV1 1440p implementations all passed whole-top lint. They need the timing-qualified static QDB before they can be routed together with this revision. [Ninth common base persona source checks](pr-common-v9-implementations-source-validation.json)

The ninth common base assembled and exported its static QDB. The five PCIe link-state captures passed setup in all four corners with **+0.255 ns** worst slack. All 37 PR request signals passed their audited setup and hold constraints with **+17.535 ns** and **+0.783 ns** worst slack. The remaining setup misses were **0.145 ns** on PCIe RX capture and **0.108 ns** from ProRes row-write control into the codec. The live PR playlist still requires timing closure. [Ninth common base fit and constraint audits](pr-common-v9-fit.json)

The tenth common source places seven PCIe RX capture registers at sites verified in earlier fits and buffers the ProRes row writer input. The matching three implementation source revisions passed whole-top lint. [Tenth common base persona source checks](pr-common-v10-implementations-source-validation.json)

The tenth common base assembled with **+0.179 ns** codec setup, **+0.270 ns** Bank A setup and **+3.407 ns** PR bridge setup. All 37 PR request bits passed the setup and hold audit. The remaining global setup miss was **0.146 ns** from the PCIe hard IP into the vendor's LTSSM state capture. Hold, recovery, removal and minimum pulse-width checks passed. [Tenth common base fit and constraint audits](pr-common-v10-fit.json)

The eleventh common base passed the ten targeted PCIe captures with **+0.149 ns** worst setup and **+0.642 ns** worst hold across all four corners. All 37 PR request bits passed at **+18.051 ns** setup and **+0.761 ns** hold. The global setup miss narrowed to **0.085 ns** on a different PCIe receive capture. Hold, recovery, removal and pulse-width checks passed. [Eleventh common base fit and constraint audits](pr-common-v11-fit.json)

The twelfth common base assembled and exported its static QDB. Its five targeted PCIe receive captures passed with **+0.245 ns** worst setup and its seven scatter-gather register captures passed with **+0.343 ns**. All 37 PR request bits passed at **+17.906 ns** setup and **+0.751 ns** hold. Remaining PCIe receive setup misses were **0.015 ns** at end-of-packet and **0.010 ns** at data bit 97. Hold, recovery, removal and minimum pulse-width checks passed. The three matched persona source trees passed elaboration and await a timing-qualified QDB. [Twelfth common base fit](pr-common-v12-fit.json) · [Matched persona source checks](pr-common-v12-implementations-source-validation.json)

The thirteenth common base assembled. The two targeted receive paths passed with **+0.385 ns** setup at end-of-packet and **+0.339 ns** at data bit 97. All 37 PR request bits passed at **+18.066 ns** setup and **+0.737 ns** hold. The worst remaining setup misses were **0.044 ns** at PCIe receive bit 96, **0.034 ns** at bit 105 and **0.023 ns** from receive decoding into the scatter-gather sweep counter. The other four checks passed. Three matched persona source trees passed elaboration. The timing check rejected importing the new QDB and mask artifacts into those projects. [Thirteenth common base fit](pr-common-v13-fit.json) · [Matched persona source checks](pr-common-v13-implementations-source-validation.json)

Earlier fits measured positive setup and hold for both remaining receive bits at unoccupied candidate sites. All eight sweep-counter bits share an enable path through the address-format selection. The follow-up review identifies the exact candidate sites and the command-decode path for the next timing revision. [Routed path review](pr-common-v13-follow-up-path-review.json)

The V14 source revision applies those two receive placements and predecodes the scatter-gather start address separately for the 3DW and 4DW formats. The differential RTL run matched **17,839 cycles**, including 4,096 address-field values for each format and two stalled scatter-gather transfers with 608 matching data beats. The start cycle and completion markers matched the previous source. The optional 1440p implementation and both 1080p source revisions passed top-level elaboration. [V14 source and replay audit](pr-common-v14-source-audit.json) · [V14 geometry project](../../loadouts/hawkeye/quartus/common-pr/README.md)

The V14 routed base assembled. The targeted PCIe captures at bits 96 and 105 passed all four corners at **+0.288 ns** and **+0.361 ns** minimum setup. All 37 PR request paths passed, with **+17.786 ns** setup and **+0.841 ns** hold minimums. Bank A write-address setup missed by **0.146 ns**, and PCIe setup missed by **0.020 ns**. Hold, recovery, removal and minimum pulse width passed. The routed setup gate kept the QDB and masks out of the matched implementation builds. [V14 routed fit and named timing audits](pr-common-v14-fit.json)

The V15 routed base assembled. The targeted Bank A write-address and PCIe host-pattern paths passed at **+0.256 ns** and **+0.981 ns** setup. All 37 PR request paths passed, with **+16.488 ns** setup and **+0.797 ns** hold minimums. Bank A raster FIFO setup missed by **0.225 ns**, and PCIe receive setup missed by **0.194 ns**. Quartus used **42,659 ALMs (23.2%)**, **154 M20Ks** and **66 DSP blocks**. [V15 routed fit and named timing audits](pr-common-v15-fit.json)

The V16 routed base assembled with **+0.400 ns** setup in Bank A. The registered raster path and both moved PCIe captures passed all four corners. All 37 PR request paths passed, with **+17.613 ns** setup and **+0.778 ns** hold minimums. Setup still missed by **0.277 ns** at a PCIe receive capture and **0.043 ns** in a ProRes entropy worker. Hold, recovery, removal and minimum pulse width passed. [V16 routed fit and named timing audits](pr-common-v16-fit.json)

The V17 routed base assembled and the setup minima were **+0.305 ns** for the codec and **+0.025 ns** for Bank A. All 11 updated PCIe captures and all 37 PR request paths passed their named audits. Four PCIe captures still missed setup, with worst slack of **−0.078 ns**. V18 moves those four captures to positions with positive four-corner timing from prior routes and preserves the V17 logic and timing constraints. [V17 routed fit](pr-common-v17-fit.json) · [V18 source and placement audit](pr-common-v18-source-audit.json)

The V18 base assembled and the four relocated PCIe captures passed all four corners. The 37 audited PR request paths and the earlier Bank A write-address path also passed. Global setup still missed by **0.129 ns** from the Bank A request FIFO to host response data and by **0.090 ns** on the PCIe receive-valid path. Three other logical receive signals had setup violations, including both copies of RX bit 131. The Bank A response path and these receive captures are the next timing targets before the partial image builds. [V18 routed timing, utilization and named audits](pr-common-v18-fit.json)

V19 passed Bank A setup at **+0.025 ns**. Its four relocated PCIe captures passed, including a single RX131 capture, and all 37 PR request paths passed again. The only failing setup domain was PCIe. A four-corner scan found **10 failing physical endpoints across seven logical captures**, with worst setup **−0.128 ns**. Match the PCIe direct paths and aliases before using this base for partial image builds. [V19 routed timing and 20 named audits](pr-common-v19-fit.json)

| Persona region | ALMs needed | M20Ks | DSP blocks needed |
| --- | ---: | ---: | ---: |
| ProRes base | 61,611.1 | 148 | 130 |
| ProRes implementation | 62,003.2 | 148 | 130 |
| HEVC implementation | 6,502.0 | 132 | 4 |
| Reserved region capacity | 113,710 | 929 | 911 |

## Four-worker base replay

The four-worker PR base booted its ProRes persona at generation 1. It replayed the same six held-out UHD pictures through BAR0 and returned all 11,676 exact 1080p AV1 bytes. Both SFP+ ports passed the 50-sample link check. The campaign restored the clock profile and native SRAM image and verified that the farm PCIe state matched its initial snapshot. [Four-worker per-picture results](physical-four-worker-bar0.json)

| Boundary | Prior two-worker timing-fix image | Four-worker PR base |
| --- | ---: | ---: |
| Host upload and descriptor staging | 573.363–575.121 ms | 580.759–589.026 ms |
| Submission to fenced status | 27.720–27.781 ms | 25.400–25.436 ms |
| Output fetch and release | 1.138–1.167 ms | 1.155–1.173 ms |

The mean of the four-worker fenced service time corresponds to 39.34 fps for that interval. The sum of the three serial stages corresponds to 1.63 fps, with H2C payload transfer at 1.66 MB/s. This was an unpaced diagnostic with PCIe PIO. The integrated image has −3.172 ns codec, −2.819 ns Bank A and −7.409 ns Bank B same-clock setup slack. Timing sign-off, bulk PCIe payload transfers, sustained cadence and physical persona switching remain open. [Hardware acceptance criteria](../../docs/hawkeye-hardware-demo-plan.md#pass-criteria-and-demo-evidence)

## HEVC to AV1 flat-image replay

The standalone HEVC image booted persona 2 at generation 1. Fifteen synthetic UHD Main 8-bit access units in five closed I/P/P GOPs returned all 33,602 expected 1080p AV1 bytes. The source exercised five distinct pixel reconstructions. Fenced completion tags and timestamps matched. The identical AV1 oracle reconstructed the same I420 bytes in dav1d and libaom. The bench restored the initial clock profile and verified the native SRAM and PCIe state. [HEVC per-picture results](physical-hevc-av1-bar0.json)

| Boundary | Range | Mean |
| --- | ---: | ---: |
| Host upload and descriptor staging | 0.122–10.996 ms | 1.333 ms |
| Submission to fenced status | 37.392–40.168 ms | 38.764 ms |
| Output fetch and release | 0.227–3.061 ms | 1.313 ms |

The sum of the serial stages gives **24.15 fps** on the small synthetic access units. The codec service time alone corresponds to **25.80 fps**. TimeQuest reported worst codec setup and hold slack of −1.995 ns and −1.048 ns. For this workload, codec service itself exceeds the 31.25 ms release interval. Natural-camera access units and the common PR persona still need board qualification. [Hardware demo plan](../../docs/hawkeye-hardware-demo-plan.md)

An extended run on the same image exercised eight distinct source pictures in 24 UHD I/P/P access units. The board returned **41,320 exact AV1 bytes**, and the matched AV1 stream reconstructed identically in dav1d and libaom. Submission to fence was **37.391–40.166 ms**, and the serial stages gave **24.591 fps**. The original clocks, SRAM image and PCIe state were restored. [Extended 1080p BAR0 receipt](physical-hevc-av1-1080-24-bar0.json)

Increasing the surface-write credit limit and the native Bank A write batch to 16 reduced the worst modeled fence time from **59.129 to 29.742 ms** with the same 24 pictures. Every modeled fence completed within 31.25 ms, and the encoded bytes and independently decoded pixels matched the board baseline. The model uses 300 ns read return and 80 ns write visibility at 125 MHz codec and 200 MHz DDR clocks. The hardware pacing gate includes host upload and output fetch. [Matched HEVC memory-batch model](hevc-av1-1080-write-credits-rtl.json)

The 16-credit hardware image returned **24 exact outputs** totaling **41,320 bytes**. The mean codec fence fell from **38.582 to 22.326 ms** with the same fixture. The measured serial upload, codec and fetch stages correspond to **40.90 fps**, up from **24.59 fps**. The worst sum of the three stages was **39.09 ms** and 23 of 24 completed within 31.25 ms. The image still has routed setup violations. [16-credit board receipt](physical-hevc-av1-1080-credits16-bar0.json)

The separate PIO host mock completed all 96 pictures in a real-clock three-second run and all 19,200 pictures in a virtual-clock ten-minute run. It checked every output packet, both stock-decoder reconstructions for the short run, and PCI state restoration after successful and failed transactions. [PIO host mock receipt](hevc-av1-1080-pio-paced-mock.json)

The board returned all **96 exact outputs** on a **32 Hz** three-second BAR0 schedule. It delivered **32.01 fps** between the first and last host completions, with **zero 50 ms deadline misses** and a maximum observed latency of **40.05 ms**. The scheduled backlog reached **two pictures** against the one-picture diagnostic budget. Dav1d and libaom independently decoded all 96 outputs. The campaign verified the original clocks, SRAM and PCIe state after replay. [Three-second physical pacing receipt](physical-hevc-av1-1080-pio32-3s.json)

The December 7 acceptance campaign repeated this control at **32.011 fps**, matching all 96 outputs and both decoder reconstructions. The original SRAM image trained successfully in all 30 Gen3 ×8 restoration samples, and the before and after farm PCIe snapshots matched. [Repeated board control](physical-hevc-av1-1080-pio32-3s-repeat.json)

The same board image returned all **19,200 exact 1080p outputs** over ten minutes at **32.000 fps**. It reused complete 24-picture groups from eight distinct UHD source pictures and delivered **33,056,000 encoded bytes**. Every output arrived within the declared 50 ms budget. Release-to-host latency was **24.95 ms** median, **40.19 ms** p99, and **48.44 ms** maximum. Peak backlog was **two** in every minute against the declared limit of one. The queue was empty at every minute boundary and at final drain. Dav1d and libaom independently decoded every output to the expected I420 pixels. The original clocks, SRAM and PCIe state were restored. The replay used BAR0 PIO with bus master disabled. The image has timing violations and the ten-minute DMA gate remains open. [Ten-minute physical pacing receipt](physical-hevc-av1-1080-pio32-600s.json)

In a separate native PCIe and DDR RTL model, a 16-byte decoder and 16 Bank A write reservations completed the same 24-picture group at **32.008 fps** on a 32 Hz release schedule. The worst release-to-acknowledgement interval was **25.054 ms**, peak backlog was one, and all outputs met 50 ms. Both independent decoders matched the physical fixture. The test checked exact-tag lease retirement and quarantine after a malformed PCIe completion. The new source awaits routed timing and board replay. [Native HEVC to AV1 model](hevc-av1-1080-native-decode16-rtl.json)

The exact native image assembled with **−1.155 ns** Bank A setup on the DDR write verification compare, **−0.590 ns** codec setup and **−0.394 ns** PCIe setup. Hold, recovery, removal and pulse-width checks passed. The timing miss keeps the image out of the DMA board campaign. [Native HEVC to AV1 fit](hevc-av1-1080-native-decode16-fit.json)

The isolated CABAC change initializes the split context during an existing offset-bit cycle. The 24-picture model matched its control's exact output, decoder reconstructions and all 72 upload, fence and host-completion timestamps. Worst release to completion stayed at **25.054 ms**. Separately, both Bank A verification and owner-steering candidates matched all 24 outputs and completed within **25.303 ms**, with peak due backlog one. [Isolated timing repair models](hevc-av1-1080-native-timing-retime-rtl.json)

The combined image assembled with **−0.437 ns** Bank A setup on the codec write-address path and **−0.199 ns** codec setup on the AV1 range writer. The two directly placed PCIe capture registers passed setup and hold at all checked corners. A separate C2H validation path missed PCIe setup by **0.629 ns**, keeping the image out of the bulk DMA campaign. The 24-picture native RTL model delivered **32.012 fps**, matched both stock decoders and met all 50 ms deadlines with a **25.302 ms** worst interval. [Combined fit and exact model](hevc-av1-1080-native-composed-fit.json)

The following C2H validation and AV1 writer fit moved the worst PCIe setup miss to the H2C completion index at **0.470 ns**. The AV1 range multiplier enable still missed by **0.183 ns**. Bank A reset-to-command setup missed by **0.693 ns**. Separate write-address and H2C completion-index candidates each retained all 72 causal event timestamps, matched all 24 modeled outputs and matched both stock decoders. [C2H and range writer fit with follow-up models](hevc-av1-1080-native-c2h-range-writer-fit.json)

The composed native candidate combines the Bank A bounds and command storage, H2C completion indexing and AV1 range operands. It reproduced all 24 exact outputs and all **72 event timestamps** from the preceding model, with **32.012 fps**, **25.302 ms** worst release to acknowledgement, peak backlog one and zero 50 ms misses. Both stock decoders matched. [Portable composed project](../../loadouts/hawkeye/quartus/hevc-av1-1080p-native-duplex/manifest.json) · [Model comparison](../../loadouts/hawkeye/quartus/hevc-av1-1080p-native-duplex/model-comparison.json)

The composed image assembled with **+0.417 ns** codec setup. The worst remaining setup paths missed by **0.366 ns** into the H2C watchdog, **0.179 ns** into the Bank A write-address check and **0.006 ns** on an internal EMIF reset path. Hold, recovery, removal and minimum pulse-width checks passed. [Composed native HEVC to AV1 routed fit](hevc-av1-1080-native-composed-command-storage-fit.json)

The watchdog and address-page follow-up preserved all 24 exact outputs, both stock decodes and all 72 recorded event timestamps at 32 Hz. Its fit moved the Bank A core setup miss to the codec write FIFO's ready path at **0.176 ns** and the PCIe miss to the H2C state register at **0.394 ns**. The internal DDR PHY reset path missed by **0.465 ns**. The codec and four other global checks passed. [Watchdog and address-page routed fit](hevc-av1-1080-native-watchdog-address-fit.json)

The early-write, H2C completion and PHY launch changes preserved all 24 encoded outputs, both independent decodes and all 72 event timestamps. The model reached **32.012 fps**, with **25.302 ms** worst release-to-acknowledgement latency, peak backlog one and zero 50 ms misses. Both DDR PHY domains passed setup. The assembled image still missed PCIe setup by **0.615 ns** on the path into the DMA packet transmitter and Bank A setup by **0.284 ns** on a write-response arbitration path. The board DMA run awaits timing closure. [Matched model](hevc-av1-1080-native-early-w-h2c-phy-rtl.json) · [Early write and PHY launch fit](hevc-av1-1080-native-early-w-h2c-phy-fit.json)

The transmit and write-credit revision assembled and moved the worst PCIe setup path to C2H lease retirement at **−0.404 ns** and the Bank A path to the captured address range check at **−0.085 ns**. Hold, recovery, removal and minimum pulse width passed. [Native transmit and write-credit fit](hevc-av1-1080-native-tx-credits-fit.json)

## AVC to AV1 flat-image replay

The banked-memory AVC image accepted seven distinct native 1080p Constrained Baseline I_PCM IDRs and returned all 27,225 expected 1080p AV1 bytes through PCIe Gen3 ×8 BAR0. The byte-exact oracle decoded to the same visible I420 pixels with dav1d and libaom. The campaign verified restoration of the clocks, SRAM image and farm PCIe state. [Per-picture AVC receipt](physical-avc-av1-bar0.json)

| Boundary | Range | Mean |
| --- | ---: | ---: |
| Host upload and descriptor staging | 1,852.397–1,890.697 ms | 1,879.292 ms |
| Submission to fenced status | 38.144–39.117 ms | 38.967 ms |
| Output fetch and release | 0.250–2.643 ms | 2.286 ms |

The measured serial stages give **0.521 fps**. The roughly 3.15 MB AVC access units need about 101 MB/s of H2C payload at the 32 fps release schedule. The fenced interval also exceeds 31.25 ms in this run. Bulk ingress and codec overlap both need hardware qualification. TimeQuest reported worst setup and hold slack of −2.509 ns and −1.044 ns.

Holding two decoded bands in flight and allowing two outstanding input reads reduced the worst modeled fence time from **41.076 to 34.400 ms** across the same seven distinct AVC pictures. All four matched variants produced the same exact bytes and decoded pixels, and the two malformed-input checks retained their expected outcomes. [Matched AVC overlap model](avc-av1-1080-overlap-rtl.json)

Feeding eight raster samples per cycle with 16 outstanding line reads reduced the worst modeled fence time further to **29.761 ms**. All seven pictures finished within 31.25 ms and matched the same encoded and decoded outputs. A read-error test drained nine outstanding responses, preserved the output window, and produced an exact keyframe after reset. The wider path awaits a fit and board replay. [Matched AVC raster-window model](avc-av1-1080-raster-window-rtl.json)

The single-application-bank native PCIe RTL replay matched both six-picture groups at **31.900 fps** on a 32 Hz schedule. Worst release to acknowledgement was **36.045 ms**, peak backlog was two and all 12 pictures met 50 ms. Both stock AV1 decoders matched the reference. The test exercised opposite-slot overlap, rejected premature and stale releases, and held recovery after malformed input completions and DDR write-verification faults. [AVC to AV1 native model](avc-av1-1080-native-v5-rtl.json)

The alternate AVC parser and fenced reference alias matched **24 exact outputs** in two 32 Hz groups. Each group alternated six distinct I_PCM IDRs with a canonical 17-byte all-P-skip access unit after each IDR. The P-skip path read the fenced reconstruction and performed zero reconstruction writes. Both stock AV1 decoders matched all outputs. Comparing the same position in successive groups gave **32.000–32.004 fps**. Peak backlog was two, worst release to acknowledgement was **35.927 ms**, and the largest acknowledgement gap was **59.766 ms**. All 24 met 50 ms. The separate 31.25 ms check missed on the twelve IDRs. This profile needs routed timing and board replay. [Alternating AVC IDR and P-skip model](avc-av1-1080-native-p-skip-rtl.json)

The matching host scheduler separately verified the 96- and 19,200-picture captures in a mock. It allows a P-skip upload at release and waits for the preceding IDR fence before submitting the P-skip descriptor. Both mocks met 50 ms, with a **35.647 ms** maximum and a peak backlog of two. The long mock drained at every minute boundary. The exact module compiled against the farm kernel, and faults suppressed submission or acknowledgement as appropriate. [Mixed AVC host mock and kernel build](avc-av1-1080-p-skip-paced-mock.json)

The timing sibling with the Bank A PIO capture, C2H validation and AV1 writer stage preserved all 24 mixed output bytes, frame events and decoder results in the matched native comparison. The 12-output all-IDR replay and all eight PIO word lanes passed. Three fault cases verified zero publication for failed work. [AVC to AV1 timing sibling](avc-av1-1080-p-skip-timing-cuts-rtl.json)

## Retimed ProRes replay

An additional two-worker image registers the packet-cache request and the native AXI read-range decision. The board returned all 11,676 expected AV1 bytes from the same six camera pictures and restored its starting clocks, SRAM image and PCIe state. Submit-to-fence was **27.836–27.906 ms**, and the three serial stages correspond to **1.64 fps**. The retime improved setup slack to −0.341 ns at the codec clock and −0.814 ns at Bank A. Bank B was −0.188 ns, PCIe was −0.038 ns and worst hold was +0.015 ns. [Retimed per-picture results](physical-retimed-bar0.json)

## ProRes to AVC and HEVC board diagnostics

Both standalone PCM images booted as expected and accepted the first held-out ProRes access unit through BAR0. Both returned status `0x94`, which maps to a ProRes coefficient-token range error, with zero encoded pictures. The images had approximately −4.95 ns worst setup slack and −1.04 ns worst hold slack. The campaign restored the original clock profile, SRAM image and farm PCIe state. [Failed replay receipts](physical-prores-pcm-first-attempt.json)

The retimed HEVC image reuses the registered ProRes packet reader and DDR span check from the AV1 board image. It returned all six held-out 1080p HEVC I_PCM pictures through BAR0, for 18,899,160 exact bytes. FFmpeg and libde265 reconstructed the same visible pixels from the matched oracle. The clocks, SRAM image and farm PCIe state were restored. TimeQuest reported worst setup and hold slack of −2.948 ns and −1.028 ns. [Retimed HEVC per-picture results](physical-prores-hevc-bar0.json)

| Boundary | Range | Mean |
| --- | ---: | ---: |
| Host upload and descriptor staging | 573.269–582.607 ms | 580.833 ms |
| Submission to fenced status | 45.390–45.439 ms | 45.419 ms |
| Output fetch and release | 1,806.849–1,849.838 ms | 1,829.719 ms |

The three serial stages give **0.407 fps**. The codec service interval corresponds to **22.02 fps**. A 3.15 MB access unit requires about 101 MB/s of output payload at 32 fps. The observed BAR0 fetch was 1.72 MB/s.

The retimed AVC image also returned all six 1080p I_PCM pictures byte for byte, for 18,898,866 bytes. The matched FFmpeg reconstruction was exact. Upload averaged 575.451 ms, submission to fence took 45.383–45.430 ms, and fetch and release averaged 1,810.736 ms. The three serial stages give **0.411 fps**. The original clocks, SRAM image and farm PCIe state were restored. Worst setup and hold slack were −2.648 ns and −1.029 ns. [Retimed AVC per-picture results](physical-prores-avc-bar0.json)

With the same six inputs preloaded, a four-sample reader and four-byte PCM output path reduced the worst joined model time from **46.646 to 28.484 ms** for both outputs. The reader-to-fence phase fell from 25.987 to 7.824 ms. All six encoded packets per route matched their respective board captures byte for byte, and stock reconstruction matched. Both candidate board tops passed structural lint and await routed timing and board replay. [Matched ProRes PCM egress receipts](prores-pcm-packed-egress-rtl.json)

## AVC and HEVC input to PCM output on HawkEye

The two standalone AVC-input images each replayed six distinct native 1080p Constrained Baseline I_PCM IDRs. They returned 18,898,866 exact AVC bytes and 18,899,160 exact HEVC bytes. The matched streams reconstructed to the expected visible I420 pixels with FFmpeg, with a second libde265 match for the HEVC output. [AVC output receipt](physical-avc-avc-bar0.json) · [HEVC output receipt](physical-avc-hevc-bar0.json)

| Output | Mean upload | Submit to fenced status | Mean fetch and release | Serial stage rate |
| --- | ---: | ---: | ---: | ---: |
| AVC | 1,887.776 ms | 56.102–56.107 ms | 1,825.364 ms | 0.265 fps |
| HEVC | 1,879.896 ms | 56.101–56.110 ms | 1,825.201 ms | 0.266 fps |

Paired I_PCM ingress and a four-byte egress path reduced the worst modeled AVC → AVC fence time from **33.038 to 22.875 ms** with preloaded input. All six access units matched the board output and FFmpeg reconstruction. The candidate advances the AVC header sequence only after successful output publication. Startup and midstream fault tests drained and reproduced the exact subsequent outputs. [Matched AVC ingress and egress model](avc-avc-1080-paired-pcm-rtl.json)

In a separate full native PCIe and DDR RTL replay, increasing the output write credits from four to eight improved first-to-last host delivery from **27.73 to 30.52 fps** for AVC → AVC and from **27.73 to 30.59 fps** for AVC → HEVC. Each six-picture test used a 32 Hz release schedule. Peak backlog fell from three to two and worst release-to-host latency fell from about 86.26 to 62.05 ms. All six still exceeded 50 ms. Both streams matched stock reconstruction. A write-verification fault inhibited output and released credits after drain, and the next submission using the same slot matched. [Native PCM output-credit comparison](avc-pcm-1080-native-egress-credits-rtl.json)

The first HEVC-input images accepted the same 1,945-byte access unit that passed the HEVC → AV1 board run. HEVC → AVC reported `0x96` and HEVC → HEVC reported `0x97`, both Annex B framing failures before any output. The retimed candidates added a registered compressed-byte handoff and the verified static read preflight. Joined RTL matched the original outputs for six HEVC → AVC inputs and 15 HEVC → HEVC inputs. The playlist restored the initial clocks, SRAM image and farm PCIe state. [First HEVC input attempts](physical-hevc-pcm-first-attempt.json)

The retimed HEVC → AVC image reported `0x92` on the same first access unit. Its Annex B status flags a malformed NAL header. JTAG reproduced the same failure on the same image, narrowing the investigation to the shared DDR and codec path. Both campaigns produced zero encoded pictures, passed all 50 samples on both SFP+ links and restored the initial clocks, SRAM image and farm PCIe state. TimeQuest reported −4.483 ns worst setup and −1.056 ns worst hold. [Retimed BAR0 and JTAG attempts](physical-hevc-avc-retimed-first-attempt.json)

The retimed HEVC → HEVC image also returned `0x92` on the same first access unit. It produced zero encoded pictures, passed all 50 samples on both SFP+ links, and restored the initial clocks, SRAM image and farm PCIe state. TimeQuest reported −4.335 ns worst setup and −1.074 ns worst hold. [Retimed HEVC to HEVC attempt](physical-hevc-hevc-retimed-first-attempt.json)

The instrumented HEVC → AVC image returned `0x9e` on that access unit. The native Bank A probe matched the first 64 and last 25 packet bytes, with one difference in its eight-word rolling signature. After the response crossed into the codec clock domain, the first visible mismatch was byte 13. The serializer and Annex B probes recorded the same changed prefix and byte signature. In RTL, changing byte 26 from `0x03` to `0x01` reproduced the invalid NAL header `0x0000` at offset 27 by creating a false start code. The board produced zero encoded pictures and restored the starting clocks, SRAM image and farm PCIe state. [Physical ingress probe](physical-hevc-avc-ingress-probe.json)

The registered scratch read mailbox matched all 64 prefix bytes in both clock domains on the next board replay. The native and codec-side full-packet signatures still differed from the fixture and from each other. Five of the final 25 visible bytes changed between the two probes. The Annex B parser flagged a `0x0000` header at offset 390, and the frame returned `0x96` with zero encoded outputs. The original bench state was restored. [Physical mailbox retest](physical-hevc-avc-scratch-mailbox-retest.json)

The next 1080p HEVC → AVC image registered the native Bank A return as well. The board reported `0x94` on the first access unit. All 61 responses had valid metadata in both traces. The first captured byte mismatch appeared at offset 48 on the native side and offset 15 on the codec side. The serializer and Annex B parser consumed all 1,945 bytes and recorded the same altered byte signature. Both SFP+ links passed all 50 samples. The campaign restored the original clocks, SRAM and PCIe state. [Registered Bank A board retest](physical-hevc-avc-1080-native-emif-failure.json)

The packed-decoder and 16-reference-read diagnostic image reported the expected persona but rejected a write to DDR data register `0x72` during the first 1,945-byte access-unit upload. The board produced zero outputs. Both SFP+ links passed 50 samples and the campaign restored the original clocks, SRAM and farm PCIe state. The fitted image had negative setup, hold and recovery slack. [Packed 1080p board attempt](physical-hevc-avc-1080-packed16-ref16-bar0.json) · [Portable sources](../../loadouts/hawkeye/quartus/hevc-avc-1080p-packed16-ref16/manifest.json)

The same fitted SOF rejected the same DDR data register on the same first access unit through JTAG. The write failed in the upload loop before frame submission. This reproduces the failure with both access paths to Bank A. The first rejected byte and the underlying AXI response are unknown for that image. The JTAG campaign verified the same restoration. [Paired JTAG control](physical-hevc-avc-1080-packed16-ref16-jtag.json)

The registered 16-entry follow-up matched the modeled codec replay with **30.552 ms** worst fenced service and all 487 modeled PIO upload words. The fitted board image again booted persona 8, then BAR0 rejected DDR data register `0x72` during the first 1,945-byte access unit before frame submission. It returned zero encoded outputs. The board restored its original clock profile, native SRAM image and farm PCIe state. The PHY setup miss improved to **0.426 ns**, and the image still missed Bank A core setup by **5.657 ns** and recovery by **3.169 ns**. [Registered 16-entry board attempt](physical-hevc-avc-1080-registered16-bar0.json)

JTAG with the same registered SOF rejected register `0x72` at **byte 8**. The mailbox still showed DDR address `0x8` and stream status `0x00000301`. The probe stopped before frame submission. The original clocks, SRAM image and PCIe state were verified after the test. [Registered 16-entry JTAG control](physical-hevc-avc-1080-registered16-jtag.json)

A separate JTAG probe set the address before each of 21 input-aperture writes. It recorded **12 accepted writes and nine rejections**, with rejections on six 32-bit word lanes. The lane-2 word `0x40010000` passed at byte 40 and was rejected at bytes 8 and 104. All rejected writes held the DDR cursor and stream status `0x00000301`. The campaign submitted zero frames and verified restoration. [Registered 16-entry JTAG word probe](physical-hevc-avc-1080-registered16-jtag-words.json)

The 1440p HEVC → AVC image that previously returned 18 exact pictures accepted all **21 matched JTAG writes**. Each write advanced the DDR cursor exactly four bytes, including the lane-2 writes at bytes 8 and 104. Both images ran on the same board, using the same write sequence and values. The 1440p control submitted zero frames and verified restoration. A separate 1080p fit carries the 1440p image's transport configuration. [1440p image JTAG word control](physical-hevc-avc-1440-jtag-word-control.json)

The 1080p image with the 1440p transport settings completed the BAR0 upload and submitted the first 1,945-byte access unit. It returned `0x97` during Annex B framing, with zero encoded output. The original clocks, SRAM image and PCIe state were restored. TimeQuest reported worst setup, hold and recovery slack of **−5.307**, **−1.043** and **−4.143 ns**. [BAR0 transport control](physical-hevc-avc-1080-transport-1440-bar0.json) · [Routed fit](hevc-avc-1080-transport-1440-fit.json)

The same SOF and 1,945-byte access unit reproduced `0x97` over JTAG after upload and frame submission. The Annex B status reports invalid preamble, NAL header and escape or zero syntax. The replay produced zero output and verified restoration. [Matched JTAG transport control](physical-hevc-avc-1080-transport-1440-jtag.json)

The HEVC output sibling with the eight-entry transport also completed BAR0 upload of the first 1,945-byte input. Its first frame returned `0x9f`, the Annex B mask that also includes truncated or empty NAL syntax, and produced zero output. The campaign restored the clocks, SRAM image and farm PCIe state. Worst routed setup, hold and recovery slack were **−5.570**, **−1.058** and **−3.939 ns**. [HEVC output BAR0 transport control](physical-hevc-hevc-1080-transport-1440-bar0.json) · [Routed fit](hevc-hevc-1080-transport-1440-fit.json)

The same HEVC output SOF and access unit reproduced `0x9f` over JTAG, with zero encoded output. This replay restored the clock profile, native SRAM image and farm state. The native PCIe link passed 30 of 30 samples at Gen3 ×8. Both SFP+ links passed 50 of 50 diagnostic samples. [HEVC output matched JTAG control](physical-hevc-hevc-1080-transport-1440-jtag.json)

The AVC output trace image adds three read-only JTAG snapshots at DDR write verification, codec scratch reads and frame tag capture. All six snapshot crossings met their routed skew and net-delay limits, with **+3.407 ns** minimum margin. Full-image setup, hold and recovery still missed by **5.288**, **1.074** and **3.886 ns**. [Trace image routed fit](hevc-avc-1080-first-au-trace-fit.json) · [Trace profile](../../loadouts/hawkeye/quartus/hevc-avc-1080p-first-au-trace/manifest.json)

The trace image completed all **61** ordered scratch reads for the matched 1,945-byte first access unit. The first captured difference was byte **4**, `0x46` in the fixture and `0x44` at the codec. The capture had **17** mismatches in the 64-byte prefix and **13** in the 25-byte tail. The write-verification snapshot qualified four of its expected 487 words before freezing incomplete. It cannot establish whether the bytes already differed at write verification. The tagged frame returned `0x9e` with zero output, and the board and farm restoration checks passed. [Tagged first-access-unit hardware receipt](physical-hevc-avc-1080-first-au-trace-jtag.json)

A second run used the same SOF and input and sampled the write-verification counter during upload. The observer had already flagged invalid order with a count of two after the second host write, before frame submission. The host cursor still reached 1,948 padded bytes after 487 writes. All 61 codec scratch reads had valid ordering and response metadata. Byte 4 differed again, and 22 sampled byte differences had the same offset and value in both runs. The tagged frame returned `0x96` with zero output. Board and farm restoration passed. A new source-only diagnostic records the first observed verification event that fails qualification. Its directed model distinguished duplicate, wrong-address and wrong-mask records. [Upload-time board receipt](physical-hevc-avc-1080-first-au-upload-watch-jtag.json) · [First-invalid diagnostic model](../../loadouts/hawkeye/quartus/hevc-avc-1080p-first-invalid/model-comparison.json)

The first-invalid image assembled and passed all 30 trace CDC skew and net-delay checks. A separate Bank A audit measured setup misses within the observer, including **3.943 ns** into its read sample and **3.510 ns** into its verification metadata. The application also missed full-design setup, hold and recovery. The sampled invalid record can guide diagnosis once its metadata paths are timing-qualified. [First-invalid fit and observer timing](hevc-avc-1080-first-invalid-fit.json)

The board retry acknowledged all 487 upload writes and reproduced status `0x96` with zero encoded bytes for tag `(1, 0, 0)`. The stored trace readout changed its constant schema and input extent in the same bit columns as sampled data. TimeQuest found setup misses on all four affected mailbox bits, with **−4.031 ns** at bit 22. The codec and descriptor control mailboxes met setup on the audited readout paths. The codec trace reported 61 ordered reads and a byte mismatch at offset four. The host checked restored clocks, native SRAM link and PCIe state. The stored trace fails schema validation, so the run leaves DDR write attribution open. [Physical first-invalid retry](physical-hevc-avc-1080-first-invalid-retry.json) · [Routed readout audit](hevc-avc-1080-first-invalid-fit.json) · [Retimed observer tests](../../loadouts/hawkeye/quartus/hevc-avc-1080p-first-invalid-observer-retime/README.md)

The fitted CSR relay raised the previously failing response-to-mailbox boundary to **+1.119 ns** worst setup. The upstream relay-to-response-register path missed by **4.030 ns**, and the passive observer's AR-to-start path missed by **5.214 ns**. The separate controls and bundled trace CDC checks passed. The image remains ineligible for physical trace attribution. [CSR-relay fit and four-corner audits](hevc-avc-1080-first-invalid-csr-relay-fit.json)

The four-sample PCM path preserved six exact joined HEVC inputs for each of the AVC and HEVC outputs. Worst modeled submit-to-fence time fell from **51.887 to 33.974 ms** with direct AXI memory responses. In the separate native HEVC → AVC model, raising decoder and native write-batch credits to 16 reduced worst service from **75.817 to 48.083 ms**. Raising packed egress write credits to 16 reduced it again to **40.814 ms**. All six native-model frames still exceeded 31.25 ms. The fault tests verified ordered drain and exact output after reset. [Matched packed HEVC PCM models](hevc-pcm-1080-packed-credits-rtl.json)

Overlapping adjacent coding-unit reads, doubling the supported decoder output word to 16 bytes, and reserving 16 reference lines across four ordered bursts reduced the worst native modeled service to **29.562 ms for AVC** and **29.561 ms for HEVC**. Each route matched all six access units across two distinct source reconstructions, with no modeled interval above 31.25 ms. The AVC capture matched FFmpeg, and the HEVC capture matched both FFmpeg and libde265. The tests used preloaded descriptors, a single modeled 256-bit DDR Bank A and 125/200 MHz clocks. Reference faults and output write faults drained without releasing corrupt output and restarted on the exact input. Routed timing and board replays remain open for these variants. [Matched reference-prefetch models](hevc-pcm-1080-reference-prefetch-rtl.json)

The packed models with the registered DDR bridge matched all six outputs per route. With 16 write entries, both reached **30.552 ms** worst submission to fence. Reducing that pool to eight on the same packed AVC path raised worst service to **38.228 ms**. The output path stayed near **9.285 ms**. Fault tests withheld the failed output, drained issued responses and reproduced an exact IDR after reset. The fixture uses two distinct source reconstructions. Host transfers, timing and board cadence remain open. [Registered packed PCM model](hevc-pcm-1080-registered-packed-rtl.json)

The next reader registers the two raster rows and sample position before averaging. In the directed test it matched all **783,360 sample words** and **391,680 DDR read addresses** through stalls. It sustained one word per cycle across 192-word runs. Injected response and last-beat errors drained accepted reads and held the final buffered sample until accepted. The six-picture joins still matched the AVC and HEVC streams and independent decoder output, with worst codec service **30.531 ms** on each route. Routed timing and board replay remain open for the new reader. [Registered raster reader model](hevc-pcm-1080-registered-row-rtl.json)

The native two-slot HEVC → AVC and HEVC → HEVC RTL replays each returned **24 exact outputs** from eight distinct UHD source pictures at **32.051 fps** on a 32 Hz release schedule. Both had peak backlog two and zero 50 ms misses. Worst release to acknowledgement was **44.749 ms** for AVC and **44.753 ms** for HEVC. All 23 successor pictures entered the codec while the preceding output lease remained active. Both streams matched stock reconstruction and the DMA fault tests verified quarantine. Each fixed host scheduler separately retired 19,200 outputs in a mock and rejected corrupted data and stale tags before acknowledgement. The compact journals occupied 77.36 MB each. Routed timing and physical cadence remain open. [Native HEVC PCM cadence models and fixed host audit](hevc-pcm-1080-native-duplex-rtl.json)

## Native payload fit

An unprivileged readiness audit matched 13 staged kernel modules to the running farm kernel, the published source pins and the reviewed module hashes and build IDs. The receipt records the fixture firmware availability and the prerequisites for installing a selected fixed native replay after its image qualifies. [Farm native DMA readiness](farm-native-readiness.json)

The larger-raster readiness matrix matches the 1440p ProRes and both UHD AV1 models to their exact sources, host modules and fixtures. A fresh UHD HEVC replay reproduced 24 modeled outputs, all 72 event timestamps and both stock decoder reconstructions at **15.000 fps**, with **41.986 ms** maximum release-to-host latency. Physical host-inclusive rates remain open. [Larger-raster readiness](larger-raster-native-readiness.json)

Quartus routed and assembled two fenced PCIe payload candidates. The first missed 250 MHz PCIe setup by **2.031 ns** from the H2C byte counter to the asynchronous write FIFO. Registering the H2C write reduced that miss to **1.427 ns**. The worst PCIe path now runs from the host source address to completion payload storage. The retime also reported −1.531 ns on Bank A setup and +0.015 ns worst hold. Physical bulk transfer testing requires a timing-qualified image. [First fit](native-payload-fit.json) · [Retimed fit](native-payload-retimed-fit.json)

The next assembled candidate moved the worst PCIe path to the completion address check and reduced the PCIe setup miss to **1.234 ns**. Bank A setup was −1.206 ns, codec setup was −0.278 ns and Bank B setup was −0.021 ns. Worst hold was +0.014 ns. The physical DMA test remains open. [Latest routed payload fit](native-payload-v9-fit.json)

The two-slot host scheduler passed 19,200 exact pictures in a deterministic transport mock at 32 fps. The mock reached 31.9998 fps between the first and last completion, with zero misses at a 50 ms playout budget and a peak backlog of two. Injected stale tags, timeouts and corrupt data prevented release. The trace records modeled stage times. The integrated hardware run remains open. [Paced host mock](native-duplex-paced-mock.json)

The two-slot native image routed and assembled with setup misses of **2.560 ns on Bank A**, **2.118 ns on the codec clock**, **1.948 ns on PCIe** and **0.945 ns on Bank B**. The worst hold slack was +0.014 ns. Physical DMA remains gated by routed timing. [Two-slot native fit](native-duplex-v1-fit.json)

The next two-slot native image reduced the Bank A setup shortfall to **1.427 ns**, the PCIe shortfall to **0.581 ns**, and the Bank B shortfall to **0.899 ns**. The worst setup path ran from the codec reset synchronizer to a packet-cache request register and missed by **2.121 ns**. The Bank A core-to-PHY path missed by **0.205 ns**. Hold, recovery, removal and pulse-width checks passed. The receipt identifies each path and its TimeQuest corner. Physical DMA remains gated by setup closure. [Retimed duplex fit](native-duplex-v2-fit.json)

The third duplex image assembled with **−0.775 ns** codec setup, **−0.487 ns** Bank B setup, and **−0.325 ns** PCIe setup. The remaining worst path ran from a Bank A hard memory controller register to the write issue register and missed setup by **1.558 ns**. Bank A also missed by **0.382 ns** into the PHY. Hold, recovery, removal and pulse-width checks passed. Bulk DMA remains open. [Third duplex fit](native-duplex-v3-fit.json)

The single-application-bank duplex image assembled with **−1.219 ns** worst setup from the DDR read buffer to the 32-bit BAR0 response register. PCIe setup missed by **0.236 ns** and codec setup by **0.040 ns**. Worst hold, recovery, removal and pulse-width slack were positive. A follow-up source captures the full DDR response before selecting the BAR0 lane. The isolated tests checked 97 read cases, eight writes, 72 malformed responses and reset, and the complete native wrapper replay still passed. Routed timing and physical DMA remain open. [Single-bank duplex fit](native-duplex-v5-fit.json)

The 16-sample ProRes → AV1 candidate assembled with **−1.143 ns** Bank A setup from the DDR return owner to the BAR0 response register, **−0.452 ns** PCIe setup from C2H length to terminal status, and **−0.203 ns** codec setup in the entropy reader. The remaining four timing checks passed. [16-sample ProRes to AV1 fit](prores-av1-1080-native-p16-fit.json)

The follow-up combines a full-width Bank A PIO capture, a C2H validation cycle, and a ProRes DC-prefix change. Its twelve-picture high-detail 40 Hz model matched every recorded frame event and both independent AV1 reconstructions. It delivered **39.950 fps** with a **46.026 ms** maximum release-to-fetch interval and zero 50 ms misses. The fitted image still missed Bank A arbitration by **0.983 ns**, codec setup by **0.619 ns**, and PCIe transmit-ready setup by **0.401 ns**. [16-sample ProRes timing changes and 40 Hz model](prores-av1-1080-native-p16-c2h-dc-rtl.json) · [Routed ProRes follow-up](prores-av1-1080-native-p16-c2h-dc-fit.json)

A separate C2H RTL test checked 131,109 bytes through the EMIF read bridge with modeled memory responses. Four-beat DDR reads reduced the request count from 4,098 to 1,025 and increased modeled transfer rate from 97.94 to 342.64 MB/s with 300 ns read return latency. The test checked exact byte enables, guard bytes and an ordered final marker. The larger transfer uses an experimental lease-size parameter. [Burst transfer model](native-c2h-burst-rtl.json)

A one-slot PCM wrapper with a burst-aware asynchronous read crossing transferred a complete **3.15 MB** AVC or HEVC output in about **10.60 ms** at **297 MB/s** in the model. Both captures matched the first packet of the corresponding board replay, and FFmpeg reconstructed the expected frame. Ordered responses, backpressure, guards, malformed replies and quarantine passed. Fitted CDC timing and transfer performance alongside a running codec remain open. [Full-frame PCM transfer model](native-pcm-c2h-async-rtl.json)

The compact PCM host mock compared every captured byte against the six-picture AVC oracle before releasing each lease. It retained those six outputs and one timing and integrity record per picture. The 19,200-picture nominal trace occupied **20.7 MB**, reached a modeled 32 fps with zero 50 ms deadline misses, and the scorer detected the single late picture in a separate fault run. [Compact PCM cadence mock](avc-pcm-compact-paced-mock.json)

A separate one-slot native C2H RTL test delivered a preloaded **3,149,811-byte** ProRes to AVC output in **10.600 ms** from GO to the ordered marker. The compact host verifier compared the complete payload and guards before issuing the modeled BAR acknowledgement and releasing the codec lease. Injecting corruption near the tail left both reservations held with zero success records. The result covers output transport and retirement in simulation. [Native C2H retirement receipt](native-pcm-c2h-retirement-rtl.json)

The two-slot 1080p ProRes → AVC candidate kept decoded and encoded buffers disjoint and transferred **3,149,811 bytes** through each modeled native C2H slot in **10.335 ms**. The joined RTL replay matched all 12 outputs in each fixture. Held-out pictures reached **31.994 fps**, with a peak backlog of two and no 50 ms deadline misses. High-detail pictures reached **31.918 fps**, with **12 of 12** exceeding 50 ms. The kernel module compiled on the farm, and the compact verifier checked a synthetic 19,200-picture journal and retained one complete group in **20.7 MB**. The DMA image and the pace figures await physical qualification. [Two-slot PCM model and host evidence](prores-avc-1080-native-duplex-rtl.json)

The routed ProRes → AVC native image passed the checked Gray-pointer skew and net-delay constraints for both banks. Worst checked slack was **+1.556 ns** for skew and **+1.493 ns** for net delay. Bank A setup was **−2.985 ns** from the AVC reader's band register to the DDR address buffer. The registered address candidate used one application bank and eight write credits in a six-picture native RTL replay. It delivered **31.432 fps** on a 32 Hz schedule, matched the exact capture and stock reconstruction, and met the 50 ms budget with **48.395 ms** worst release to acknowledgement. A write-verification fault withheld output and drained 36 writes before a same-slot retry delivered exact pixels. [Native geometry timing and retime evidence](native-geometry-fit-and-retime.json)

The registered-address candidate assembled. Its worst Bank A setup miss was **2.741 ns** from the DDR return ID to the PCM reader's line storage. PCIe setup missed by **0.780 ns** through the C2H response buffer and codec setup by **0.394 ns** in the ProRes entropy reader. The remaining four timing checks passed. [Registered-address ProRes to AVC fit](prores-avc-1080-native-reader-fit.json)

The next ProRes → AVC source captures the Bank A and PCIe read responses and uses the registered ProRes DC prefix. At 32 Hz in the native RTL model, it produced all **12 exact AVC outputs** across held-out and high-detail camera inputs, with matching FFmpeg pixels, **31.079 fps** delivered and **48.056 ms** maximum release to acknowledgement. It met every 50 ms deadline with a peak backlog of two. A forced write error fenced zero bytes, drained all accepted writes, and permitted a same-parity retry with exact bytes and pixels. Routed timing and board pacing remain open. [Combined ProRes to AVC native model](prores-avc-1080-native-read-cuts-rtl.json)

The combined ProRes → AVC image assembled. Setup missed by **1.524 ns** from the C2H address FIFO into a PCM reader enable, **1.100 ns** from the ProRes row writer into a codec DSP and **0.302 ns** from PCIe hard IP into the RX error capture. The other four timing checks passed. [Combined ProRes to AVC routed fit](prores-avc-1080-native-combined-fit.json)

The next source combines the queued reader address, buffered ProRes writer and measured PCIe RX error placement. It matched all 12 mixed-camera outputs at **31.072 fps** in the 32 Hz model, with **48.028 ms** maximum release to acknowledgement and zero 50 ms misses. Injected DDR write failure withheld the output, drained outstanding responses and recovered exact reconstruction on the same slot. [Portable combined model and fault evidence](../../loadouts/hawkeye/quartus/prores-avc-1080p-native-duplex/model-comparison.json)

In the six-picture native ProRes → HEVC RTL replay, increasing egress credits from four to eight yielded **31.498 fps** on a 32 Hz release schedule. Worst latency for the held-out fixture fell from **61.842 to 47.918 ms**, with zero 50 ms misses. The separate high-detail fixture reached **30.141 fps** with a worst latency of **66.531 ms**. With 256-byte H2C reads and the single-bank transport, it reached **30.893 fps** and **60.042 ms**. All six still exceeded 50 ms in both high-detail runs. Each capture matched its exact oracle and both stock HEVC decoders. [ProRes to HEVC native egress comparison](prores-hevc-1080-native-egress-rtl.json)

The 16-credit ProRes → HEVC timing sibling registers Bank A and PCIe read responses and retains the ProRes DC-prefix lookup. It matched all **12** held-out and high-detail outputs with FFmpeg and libde265 in the native 32 Hz model. Delivered cadence was **31.078 fps**, worst latency was **47.988 ms**, and all 50 ms deadlines passed with peak backlog two. The control and candidate each fenced zero bytes on a forced write error and returned exact output after a same-parity retry. Routed timing and board pacing remain open. [Combined ProRes to HEVC native model](prores-hevc-1080-native-read-cuts-rtl.json)

Four 1080p PCM routes now meet the **50 ms** budget in causal native PCIe and DDR simulation with 256-byte H2C requests, eight-beat DDR reads for C2H and 16 egress write credits. Both ProRes routes used six held-out pictures followed by six high-detail pictures in a single 32 Hz release schedule. Both AVC input routes used six distinct AVC PCM IDRs. The exact output streams matched their stock decoder oracles, and peak scheduled backlog was two in each run. Faults in the AVC input models withheld output, drained 43 accepted writes and allowed a byte-exact same-slot retry with a fresh tag. Routed timing and sustained board measurements remain open. [Wide PCM transport models and fault receipts](pcm-1080-native-wide-transport-rtl.json)

| Route | Exact outputs | Modeled delivered fps | Worst release to host | 50 ms misses |
| --- | ---: | ---: | ---: | ---: |
| ProRes → AVC | 12 | 31.085 | 47.812 ms | 0 |
| ProRes → HEVC | 12 | 31.091 | 47.813 ms | 0 |
| AVC → AVC | 6 | 31.925 | 43.052 ms | 0 |
| AVC → HEVC | 6 | 31.925 | 43.063 ms | 0 |

Both AVC-input PCM models also replayed the six original pictures followed by six higher-detail camera crops. Each matched 12 outputs, delivered **31.966 fps**, met all 50 ms deadlines and drained both slots. Worst latency was **43.061 ms** for AVC output and **43.065 ms** for HEVC output. The higher-detail crop's mean adjacent-luma difference was about **70%** above the held-out group's. Both matching kernel diagnostics compiled on the farm. The active 1080p AVC parsers returned `0x20` with zero provisional pixels on a valid 17-byte P-skip access unit. They decoded the surrounding I_PCM IDRs exactly. [Mixed AVC-input models and parser-profile check](avc-pcm-1080-native-mixed-rtl.json)

The timing siblings with registered Bank A and PCIe read responses each matched the same 12 mixed-camera outputs at about **31.960 fps**. Worst release-to-host latency was **43.093 ms** for AVC and **43.098 ms** for HEVC. The stock decoders matched, both replays met 50 ms, and peak backlog was two. Each injected write error fenced zero bytes, drained outstanding writes and permitted exact same-parity retry. [Paired AVC-input timing siblings](avc-pcm-1080-native-read-cuts-rtl.json)

## Two-slot ProRes to AV1 pacing model

The four-worker 1080p model replayed 12 exact held-out frames on a 32 fps schedule. At modeled 125 MHz codec and 200 MHz DDR clocks, the first-to-last completion rate was **31.994 fps**. All 12 met a 50 ms deadline. The replay checked concurrent upload and codec work, submission during an existing output lease, and rejection of stale releases. It used bounded DDR upload service and an immediate checked fetch followed by a 25 ms output lease. PCIe calibration and physical pacing remain open. [Two-slot model receipt](prores-av1-two-slot-rtl.json)

Widening the AV1 raster link from four to eight samples per clock reduced the reader phase by about 1.51 ms on both fixtures. With a modeled 5 ms output lease and 40 Hz arrivals, worst arrival-to-fetch fell from 26.263 to 23.744 ms for the six held-out pictures and from 37.278 to 32.287 ms for the six high-detail pictures. All held-out pictures met 25 ms after the change. All six high-detail pictures exceeded it. Fenced NV12 surfaces, encoded bytes and independent AV1 decodes matched in all four runs. The experiment uses a modeled upload and an immediate checked fetch. [Matched raster-width comparison](prores-av1-raster-width-rtl.json)

A 32-line local buffer with 16 outstanding DDR reads brought worst high-detail service to **24.967 ms** at the same modeled 40 Hz release rate. With input available only at release, all six high-detail frames exceeded a 25 ms arrival-to-fetch budget and the worst took **26.589 ms**. Allowing safe prefetch brought all 12 exact pictures under 25 ms. Both experiments used immediate checked output fetch. [Matched 40 Hz raster-window model](prores-av1-40hz-raster-window-rtl.json)

The fixed 40 Hz host runner completed separate held-out and high-detail mocks of **24,000 exact pictures** each. Both delivered **39.9997 fps** with a peak scheduled backlog of two and zero 50 ms deadline misses under the injected service timings. The same timings missed every 25 ms deadline. The module compiled unprivileged for the running farm kernel. Physical DMA timing and board cadence remain open. [40 Hz host mock and farm compile](prores-av1-40hz-host-mock.json)

Reading Cb and Cr together and widening the AV1 raster feed to 16 samples reduced the worst high-detail codec interval from **26.065 to 24.624 ms**. All matched bitstreams and independent decodes were exact. In a separate zero-lead model at **123.08 MB/s** input bandwidth, the candidate completed 12 high-detail pictures near **39.95 fps**, with a **46.026 ms** worst release-to-fetch interval, peak backlog two and zero 50 ms deadline misses. Two injected chroma faults drained and recovered exact output after reset. The new source passed board-top lint and awaits routing. [Wider raster model and source seal](prores-av1-1080-fused-raster-rtl.json)

The exact follow-up board RTL, with modeled native PCIe and DDR responses, delivered **24 exact high-detail pictures** on a 40 Hz release schedule at **38.267 fps**. Both independent AV1 decoders matched. Thirteen pictures exceeded 50 ms, worst release to acknowledgement reached **63.446 ms**, and outstanding work reached three pictures. The replay polled readiness before staging each successor descriptor. That order queried the previous slot and delayed the successor while the previous output lease was active. The fixed Linux runner stages the successor first, then reads readiness for that descriptor. [24-picture native high-detail replay](prores-av1-1080-p16-native-high-detail40-rtl.json)

Using the fixed Linux runner's descriptor order, the same RTL returned all 24 exact high-detail pictures at **39.733 fps** from first to last. After the first six pictures, cadence reached **40.010 fps**. All 24 met the 50 ms budget, worst latency was **41.360 ms**, and peak backlog was two. The host submitted 22 successors before the preceding acknowledgement. Both independent AV1 decoders matched. The 24,000-picture board test remains the acceptance gate. [Matched host order and transport trials](prores-av1-1080-native-40hz-host-order-rtl.json)

The extended host-order replay delivered **72 exact pictures** from 12 complete repeats of the six high-detail inputs. It reached **39.913 fps** from first to last and **40.002 fps** after the first group. The maximum was **41.387 ms**, both stock decoders matched, and backlog stayed at two from the second release onward before draining to zero. The fitted image has **+0.086 ns** codec setup and **+0.075 ns** DDR PHY setup. Bank A setup, PCIe setup and an SFP hold check still missed by **0.730**, **0.360** and **0.035 ns**. [72-picture RTL replay](prores-av1-1080-native-40hz-72-rtl.json) · [Exact routed fit](prores-av1-1080-native-p16-owner-writer-fit.json)

Capturing the PIO address and write data before downstream acceptance preserved all 24 pictures and 72 event timestamps in the matched 40 Hz model. Worst release-to-host latency was **41.360 ms**, with peak backlog two and zero 50 ms misses. Both targeted RX and SFP captures passed all four routed corners. The full image passed hold, recovery, removal and minimum pulse width. Setup still missed by **0.443 ns** from Bank A read-ID storage to the host arbiter and **0.160 ns** into PCIe RX bit 105. [Matched high-detail model](prores-av1-1080-native-pio-offer-rtl.json) · [PIO capture routed fit](prores-av1-1080-native-pio-offer-fit.json)

## Larger-raster joined RTL

The 1440p and UHD AV1 encoders accept four planar bytes per codec cycle. Joined simulations started from compressed access units and checked the fenced AV1 bytes and independently decoded planes. The HEVC cases used six access units from two closed I/P/P GOPs. The AVC case used six distinct native 1440p I_PCM IDRs. Both ProRes runs used six distinct UHD camera pictures and verified the intermediate native planar surface. The following timings use a 125 MHz codec and 200 MHz DDR model with 300 ns read and 80 ns write visibility. [Larger-raster model receipts](wide-av1-joined-rtl.json)

A separate native UHD HEVC experiment used 24 pictures from eight closed I/P/P GOPs. The eight-sample AV1 input reduced worst serial codec time from **54.682 to 42.241 ms**, equivalent to **18.29 and 23.67 fps** for those service times. Both widths yielded identical AV1 bytes and matching dav1d and libaom output. The read and write fault checks also passed. This comparison uses modeled DDR and omits host transfers. [Matched UHD raster-width comparison](hevc-av1-uhd-raster-width-rtl.json)

| Route | Output | Worst modeled submission to fence | Reciprocal of worst service time |
| --- | --- | ---: | ---: |
| HEVC → AV1 | 2560 × 1440 | 39.496 ms | 25.32 fps |
| HEVC → AV1 | 3840 × 2160 | 53.940 ms | 18.54 fps |
| AVC → AV1 | 2560 × 1440 | 59.892 ms | 16.70 fps |
| ProRes → AV1 | 2560 × 1440 | 45.492 ms | 21.98 fps |
| ProRes → AV1 | 3840 × 2160 | 57.524 ms | 17.38 fps |

A separate HEVC experiment preloaded two compressed input slots and overlapped decoding with an eight-byte-per-cycle encoder feed. The same 125/200 MHz model replayed 48 access units from eight distinct source pictures at a 32 fps release schedule. Both output streams matched their encoded oracle and decoded identically in dav1d and libaom. The 1440p run delivered **31.79 fps** between first and last fence with a maximum release-to-fence delay of **35.08 ms**. UHD delivered **31.79 fps** with a maximum of **42.40 ms**. Both met all 48 modeled 50 ms deadlines. Host transfers, routed timing and sustained board cadence remain open. [Overlap receipts](wide-av1-joined-rtl.json)

## HEVC to AV1 at 1440p and UHD on HawkEye

The board replayed 24 UHD HEVC access units from eight distinct source pictures through each standalone output image. It returned all 90,033 expected 1440p AV1 bytes and all 239,068 expected UHD AV1 bytes. Dav1d and libaom independently decoded both hardware captures to the expected I420 planes. The campaign restored the original clocks, SRAM image and farm PCIe state. [Per-picture JTAG receipts](physical-hevc-wide-jtag.json)

| Output | Submit to fenced status | Mean JTAG upload | Mean JTAG fetch | Serial stage rate |
| --- | ---: | ---: | ---: | ---: |
| 2560 × 1440 | 56–64 ms | 1,949 ms | 4,404 ms | 0.156 fps |
| 3840 × 2160 | 69–78 ms | 1,858 ms | 11,743 ms | 0.073 fps |

At UHD, the mean fenced interval alone corresponds to 13.61 fps. The serial stage rates include the measured JTAG transfer intervals. TimeQuest reported worst setup and hold slack of −3.390 ns and −1.043 ns for 1440p and −3.342 ns and −1.054 ns for UHD. Routed timing closure and paced PCIe results remain open.

The eight-sample native UHD image returned the same **24 exact outputs** from eight distinct source pictures. The mean codec fence fell from **73.50 to 60.50 ms**, equivalent to **16.53 fps** for that stage. Fenced times ranged from **57 to 67 ms**, and the full serial JTAG replay delivered **0.0715 fps**. Dav1d and libaom independently decoded the collected bitstream. Both SFP+ links passed 50 samples and the campaign verified restoration of the starting board and PCIe state. The 15 fps host-inclusive target remains open. [Eight-sample UHD HEVC board receipt](physical-hevc-av1-uhd-p8-jtag.json)

In the single-slot UHD PCIe and DDR RTL replays, both decoder widths delivered 24 exact outputs and matched both independent AV1 decoders. The 16-byte decoder and 16 Bank A write reservations sustained the 15 Hz release schedule, with **15.00 fps** between first and last completion, a single outstanding picture and **41.738 ms** worst release to acknowledgement. All 24 met the 66.667 ms budget. The eight-byte control reached **13.66 fps** and missed all 24 deadlines. The faster source awaits a fit and hardware replay. [UHD HEVC native model comparison](hevc-av1-uhd-native-decode16-rtl.json)

The timing sibling reproduced all 24 encoded outputs and both decoded reconstructions at **15.000 fps** in the same model. Worst release to acknowledgement was **41.986 ms**, peak backlog was one, and every picture met 66.667 ms. A separate modeled check matched 32 PIO words across four consecutive output beats and retired the native C2H lease for the same packet. [Portable UHD timing sibling](../../loadouts/hawkeye/quartus/hevc-av1-uhd-native-single/manifest.json) · [Matched UHD RTL replay](../../loadouts/hawkeye/quartus/hevc-av1-uhd-native-single/model-comparison.json)

## ProRes to AV1 at 1440p on HawkEye

Six distinct UHD camera pictures produced **18,880 exact AV1 bytes** at **2560 × 1440** through BAR0. The matched bitstream reconstructed to the same I420 SHA-256 in dav1d and libaom. Both SFP+ links passed the 50-sample check, and the campaign verified restoration of the original clocks, SRAM image and farm PCIe state. [1440p per-picture BAR0 receipt](physical-prores-av1-1440-bar0.json)

| Boundary | Range | Mean |
| --- | ---: | ---: |
| Host upload and descriptor staging | 530.461–535.890 ms | 533.185 ms |
| Submission to fenced status | 45.764–45.917 ms | 45.804 ms |
| Output fetch and release | 1.823–1.842 ms | 1.830 ms |

The measured serial stages give **1.722 fps**. The mean fenced interval corresponds to **21.83 fps**. TimeQuest reported −4.770 ns worst setup on the ProRes row writer and +0.015 ns worst hold. The first 24 fps target still requires routed timing and faster service and transport.

In a matched 125/200 MHz model, the eight-byte AV1 input reduced worst fenced service from **45.492 to 39.962 ms** on the same six distinct camera pictures. All output bytes and both stock-decoder reconstructions matched the board oracle. The surface-read-to-final-pixel interval fell from **13.824 to 8.295 ms**, with unchanged memory traffic. Read and write fault tests verified drain, reset, and exact retry. The result uses preloaded packets and modeled memory service. [Matched 1440p raster-width result](prores-av1-1440-raster-width-rtl.json)

The two-slot 1440p model uploaded each next compressed picture while its predecessor was encoding. With input available at release, all 12 outputs were exact at **24.002 fps**, worst release-to-fetch was **47.446 ms**, and peak backlog was two. Every output met the 50 ms budget. With 10 ms of file-backed preavailability, worst release-to-fetch fell to **39.973 ms** and peak backlog fell to one. A separate native PCIe and DDR simulation exercised both slots and rejected early or stale release and a malformed completion. Routed timing and physical cadence remain open. [1440p native duplex models](prores-av1-1440-native-duplex-rtl.json)

The single-application-bank source with registered NV12 row addresses reproduced the 12 exact outputs at **24.002 fps**, with all 11 successor uploads overlapping codec work and no input available before release. Worst release to fetch stayed at **47.446 ms** and peak backlog was two. [Registered row-address replay](prores-av1-1440-v5-row-retime-rtl.json)

## AVC to AV1 at 1440p on HawkEye

The native 1440p bypass replayed six distinct AVC Constrained Baseline I_PCM IDRs and returned **20,977 exact AV1 bytes**. Both dav1d and libaom reconstructed the matched bitstream to the same I420 hash at **2560 × 1440**. Both SFP+ links passed the 50-sample check. The campaign verified restoration of the starting clocks, native SRAM image and farm PCIe state. [1440p per-picture BAR0 receipt](physical-avc-av1-1440-bar0.json)

| Boundary | Range | Mean |
| --- | ---: | ---: |
| Host upload and descriptor staging | 3,317.712–3,379.936 ms | 3,349.814 ms |
| Submission to fenced status | 56.496–56.541 ms | 56.526 ms |
| Output fetch and release | 2.059–2.150 ms | 2.086 ms |

The serial stages give **0.293 fps**, with most time spent uploading each 5.56 MB I_PCM access unit. The mean fenced interval corresponds to **17.69 fps**. TimeQuest reported −2.409 ns worst setup and −1.045 ns worst hold.

## ProRes to HEVC at 1440p on HawkEye

Six distinct UHD camera pictures returned **33,350,988 exact HEVC I_PCM bytes** at **2560 × 1440** through BAR0. FFmpeg and libde265 produced the same I420 hash. Both SFP+ links passed the 50-sample check. The campaign verified restoration of the starting clocks, native SRAM image and farm PCIe state. [1440p per-picture BAR0 receipt](physical-prores-hevc-1440-bar0.json)

| Boundary | Range | Mean |
| --- | ---: | ---: |
| Host upload and descriptor staging | 539.553–545.545 ms | 542.418 ms |
| Submission to fenced status | 124.649–124.775 ms | 124.690 ms |
| Output fetch and release | 3,233.742–3,245.527 ms | 3,236.653 ms |

The serial stages give **0.256 fps**. Fetching each 5.56 MB access unit was the longest stage. The mean fenced interval corresponds to **8.02 fps**. TimeQuest reported −4.580 ns worst setup and −1.051 ns worst hold.

## ProRes to AVC at 1440p on HawkEye

The first BAR0 replay reported `0xb2` before producing the first AVC picture. The lane encodes the UHD ProRes surface writer's `0xf2` write-response fault as `0xb2`. The same input packet passed in the fitted ProRes to HEVC image. The two projects use identical ProRes and PCM RTL files, with separate top and persona configurations. The failing image missed setup by **2.547 ns** on the Bank A write-response path and **3.224 ns** on the Bank A write-data path to the PHY. The campaign restored the starting clocks, native SRAM image and farm PCIe state. [First 1440p ProRes to AVC attempt](physical-prores-avc-1440-first-attempt.json)

The registered native EMIF variant reproduced `0xb2` under a corrupted write-readback response in the model and then encoded all six inputs exactly on retry. It assembled with **+0.114 ns** Bank A PHY setup slack, **−1.912 ns** Bank A core setup slack, and **−4.802 ns** worst codec setup slack. [Registered EMIF fit and model](prores-avc-1440-write-fence-fit.json)

The hardware retest returned **33,350,706 exact AVC bytes** from six distinct UHD camera inputs. FFmpeg confirmed the **2560 × 1440** I420 reconstruction. Mean upload, fenced service and fetch took **546.970 ms**, **129.129 ms** and **3,251.864 ms**, respectively, for **0.255 fps** across the serial BAR0 stages. Both SFP+ links passed all 50 samples. The campaign verified clock and SRAM restoration, 30 samples of the native Gen3 ×8 link, and matching farm PCIe snapshots. [1440p per-picture BAR0 receipt and fixture association](physical-prores-avc-1440-bar0.json)

## AVC to AVC at 1440p on HawkEye

Six distinct native 1440p AVC I_PCM inputs produced **33,350,706 exact AVC bytes** through BAR0. FFmpeg verified the corresponding **2560 × 1440** I420 reconstruction. Both SFP+ links passed the 50-sample check, and the original clocks, native SRAM image and farm PCIe state were restored. [1440p per-picture BAR0 receipt](physical-avc-avc-1440-bar0.json)

| Boundary | Range | Mean |
| --- | ---: | ---: |
| Host upload and descriptor staging | 3,315.553–3,379.064 ms | 3,348.378 ms |
| Submission to fenced status | 118.146–118.156 ms | 118.151 ms |
| Output fetch and release | 3,229.432–3,259.086 ms | 3,248.956 ms |

The serial stages give **0.149 fps**. The mean fenced interval corresponds to **8.46 fps**. TimeQuest reported −2.343 ns worst setup and −1.044 ns worst hold.

## AVC to HEVC at 1440p on HawkEye

The same six distinct native AVC I_PCM pictures produced **33,350,988 exact HEVC I_PCM bytes** through BAR0. FFmpeg and libde265 independently decoded the **2560 × 1440** capture oracle to the same I420 hash. Both SFP+ links passed the 50-sample check, and the original clocks, native SRAM image and farm PCIe state were restored. [1440p per-picture BAR0 receipt](physical-avc-hevc-1440-bar0.json)

| Boundary | Range | Mean |
| --- | ---: | ---: |
| Host upload and descriptor staging | 3,314.926–3,335.463 ms | 3,320.769 ms |
| Submission to fenced status | 118.133–118.146 ms | 118.139 ms |
| Output fetch and release | 3,224.452–3,225.410 ms | 3,224.987 ms |

The serial stages give **0.150 fps**. The mean fenced interval corresponds to **8.46 fps**. TimeQuest reported −2.446 ns worst setup and −1.028 ns worst hold.

## HEVC to AVC at 1440p on HawkEye

The first UHD HEVC access unit reached a successful AVC output fence in **138 ms** through JTAG. The board reported the expected **5,558,451-byte** output length. Its first 64 bytes matched the oracle. Both SFP+ links passed 50 samples, and the bench restored the original clocks, SRAM image and farm PCIe state. [First 1440p JTAG diagnostic](physical-hevc-avc-1440-prefix-jtag.json)

The full BAR0 replay scaled six distinct UHD Main pictures in 18 I/P/P access units and returned **100,052,118 exact AVC bytes**. FFmpeg verified the 1440p I420 reconstruction. Mean upload, fenced service and fetch took **1.232 ms**, **132.577 ms** and **3,248.735 ms**, for **0.296 fps** across the serial stages. [1440p per-picture BAR0 receipt](physical-hevc-avc-1440-bar0.json)

## HEVC to HEVC at 1440p on HawkEye

The same 18 UHD HEVC access units returned **100,052,964 exact HEVC bytes** through BAR0. FFmpeg and libde265 produced the expected 1440p I420 hash. Mean upload, fenced service and fetch took **1.240 ms**, **132.573 ms** and **3,268.244 ms**, for **0.294 fps** across the serial stages. Both SFP+ links passed all 50 samples in each HEVC route. Their shared campaign restored the original clock profile and native SRAM, returned 30 Gen3 ×8 link samples, and verified unchanged farm PCIe state. [1440p per-picture BAR0 receipt](physical-hevc-hevc-1440-bar0.json)

## Native UHD ProRes to AV1 on HawkEye

The full-resolution ProRes image replayed six distinct UHD camera packets to **3840 × 2160 AV1**. The board returned all 37,818 expected bytes. The matched AV1 stream reconstructed to the same I420 SHA-256 with dav1d and libaom. Both SFP+ links passed the 50-sample check. The campaign verified restoration of the starting clocks, native SRAM image and farm PCIe state. [UHD per-picture BAR0 receipt](physical-prores-av1-uhd-bar0.json)

| Boundary | Range | Mean |
| --- | ---: | ---: |
| Host upload and descriptor staging | 530.866–536.727 ms | 534.029 ms |
| Submission to fenced status | 57.742–57.946 ms | 57.812 ms |
| Output fetch and release | 3.636–3.680 ms | 3.654 ms |

The measured serial stages give **1.679 fps**. The mean fenced interval corresponds to **17.30 fps**. TimeQuest reported −4.900 ns worst setup on the ProRes row writer and +0.015 ns worst hold. The 15 fps host-inclusive feasibility target requires faster input transport and a timing-qualified fit.

The eight-sample raster image returned the same six exact UHD outputs. Mean submission to fence fell from **57.812 to 45.372 ms**, equivalent to **22.04 fps** for the codec stage. BAR0 upload still averaged **544.147 ms**, and the serial stages delivered **1.686 fps**. The matched bitstreams decoded in dav1d and libaom, and the campaign verified restoration of the board and farm state. The 15 fps DMA target remains open. [Eight-sample UHD board receipt](physical-prores-av1-uhd-p8-bar0.json)

## 1440p PCM joined RTL

All six PCM routes now have joined 2560 × 1440 RTL replays with at least six distinct source pictures. The ProRes routes used six UHD camera inputs and a planar 3:2 scaler. The AVC routes took six native 1440p Constrained Baseline I_PCM inputs and used the decoder's fenced planar output directly. The HEVC routes used 18 UHD Main access units across six closed I/P/P GOPs and the same planar scaling path. All six streams matched separate encoder oracles byte for byte and decoded to the expected pixels with FFmpeg. Libde265 independently matched the HEVC outputs. The worst modeled submission-to-fence times were 150.719 ms for ProRes input, 153.941 ms for AVC, and 144.463 ms for HEVC. PCM coding-unit reads and encoding took about 109.434 ms. [PCM model receipts](wide-pcm-joined-rtl.json)

In the separate 1080p AVC output encoder, a paired reference reader and four-byte PCM packer preserved ten exact archived access units and the stock-decoder reconstruction. In a matched shared-bank model with the original output stalls, the four-byte packer reduced full-change P-picture encoding from **36.52 to 12.79 ms** at 125 MHz. With an always-ready consumer the comparison was **30.09 to 11.28 ms**. Both write-fence and read-error recovery tests produced the expected next IDR. The figures cover the output encoder stage. [AVC packer model](avc-pcm-packed-egress-rtl.json)
