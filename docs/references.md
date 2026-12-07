# Standards, implementations and literature review

## Specification and reference software

| Topic | Primary material | Use in Transcodium |
| --- | --- | --- |
| ProRes | [Apple ProRes white paper](https://www.apple.com/final-cut-pro/docs/Apple_ProRes.pdf), [FFmpeg ProRes decoder](https://ffmpeg.org/doxygen/trunk/proresdec2_8c_source.html), [FFmpeg ProRes encoder](https://ffmpeg.org/doxygen/trunk/proresenc__kostya_8c_source.html) | Use the white paper for profile, target rate and format context. Use independent implementation tests to establish slice, VLC, precision, and interop behavior. |
| AVC | [ITU-T H.264](https://www.itu.int/rec/T-REC-H.264), [x264](https://code.videolan.org/videolan/x264) | Define supported profiles and coding tools. Generate stock streams and compare pixel reconstruction with FFmpeg. |
| HEVC | [ITU-T H.265](https://www.itu.int/rec/T-REC-H.265), [x265](https://bitbucket.org/multicoreware/x265_git/src/master/), [Kvazaar](https://github.com/ultravideo/kvazaar) | Build fixtures for CABAC, transforms, references, and loop filters. Evaluate encoder complexity separately from bitstream conformance. |
| AV1 | [AOM AV1 bitstream specification](https://aomediacodec.github.io/av1-spec/), [libaom](https://aomedia.googlesource.com/aom/), [dav1d](https://code.videolan.org/videolan/dav1d), [SVT-AV1](https://gitlab.com/AOMediaCodec/SVT-AV1) | Use stock decode for OBU, tile and reconstruction checks. Derive repeatable low-delay software anchors for bitrate–quality comparisons. |
| Video tools | [FFmpeg codec documentation](https://ffmpeg.org/ffmpeg-codecs.html), [FFmpeg filters](https://ffmpeg.org/ffmpeg-filters.html), [Netflix VMAF](https://github.com/Netflix/vmaf), [cocotb](https://docs.cocotb.org/en/stable/) | Generate, decode, scale and align fixtures. Pin tool versions, filter settings and the VMAF model for each benchmark. |
| Accelerator reference | [AMD MA35D product data](https://docs.amd.com/r/en-US/ds1010-ma35d/Product-Details), [AMD AMA SDK operating modes](https://amd.github.io/ama-sdk/latest/specs_and_features.html) | Benchmark comparable codec directions, scaler geometries, presets and stream counts. Record each platform's host boundary and measuring point. |

## Reading list

The [SCU200 architecture study](scu200-fpga-transcode-architectures.md) reviews systolic motion search, banked stripe streaming and elastic slice scheduling, with published results and experiments for this device.

| Paper | Question to extract for the design review |
| --- | --- |
| Wiegand et al., *Overview of the H.264/AVC Video Coding Standard*, IEEE TCSVT, 2003. [DOI](https://doi.org/10.1109/TCSVT.2003.815165) | Which prediction, transform, entropy and filtering tools must the first AVC profile include? |
| Marpe, Schwarz and Wiegand, *Context-Based Adaptive Binary Arithmetic Coding in the H.264/AVC Video Compression Standard*, IEEE TCSVT, 2003. [DOI](https://doi.org/10.1109/TCSVT.2003.815173) | Which state dependencies constrain bins per clock and which paths can be pipelined? |
| Sullivan et al., *Overview of the High Efficiency Video Coding (HEVC) Standard*, IEEE TCSVT, 2012. [DOI](https://doi.org/10.1109/TCSVT.2012.2221191) | How do CTUs, variable partitions, intra/inter tools and filters affect reference storage and decoder area? |
| Han et al., *A Technical Overview of AV1*, Proceedings of the IEEE, 2021. [DOI](https://doi.org/10.1109/JPROC.2021.3058584) · [Open preprint](https://arxiv.org/abs/2008.06091) | Which partition, predictor and filter subset gives the best first quality gain for a bounded encoder? |
| Mukherjee et al., *An Overview of Core Coding Tools in the AV1 Video Codec*, PCS, 2018. [Author publication page](https://research.google/pubs/an-overview-of-core-coding-tools-in-the-av1-video-codec/) | Which AV1 tools can be ablated before paying for entropy, state and larger reference windows? |
| Sjövall et al., *High-Level Synthesis Implementation of an Embedded Real-Time HEVC Intra Encoder on FPGA for Media Applications*. [Publication and manuscript](https://researchportal.tuni.fi/en/publications/high-level-synthesis-implementation-of-an-embedded-real-time-hevc/) | How do lane replication and scheduling scale on Arria 10? Record the two-card topology, intra-only scope and software control boundary. |
| Sjövall et al., *uvgKvazaarHW: Open-Source Hardware HEVC Intra Encoder*. [Publication](https://researchportal.tuni.fi/en/publications/uvgkvazaarhw-open-source-hardware-hevc-intra-encoder/) | Compare tested intra tools, kernel interfaces, implementation language and resource units before considering reuse. |
| Wang et al., *Image Quality Assessment: From Error Visibility to Structural Similarity*, IEEE TIP, 2004. [Author manuscript](https://live.ece.utexas.edu/publications/2004/zwang_ssim_ieeeip2004.pdf) | How should full-reference crops, ranges and pooling be fixed for comparable encoder experiments? |

For the literature review, extract the silicon and tool version, clock, picture format and cadence, codec tools, FPGA/CPU boundary, memory layout, FPGA quantities, board count, power boundary and bitrate–quality data for every result. Compare complete systems and isolated blocks in their own contexts. Look for papers on 4K60 polyphase scalers, reduced-search motion estimation with strip reuse, and multi-symbol AV1 range coding with context storage before committing to their designs.
