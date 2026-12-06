# HawkEye ProRes to AV1 BAR0 diagnostic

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

## Partial-reconfiguration artifacts

Quartus routed and assembled the four-worker ProRes base and separate ProRes and restricted HEVC implementations. It verified the two implementation images against the same static QDB, partition mask, static mask and base SRAM image. All three reported PR bitstream ID `0xF21D9776`. The worst integrated setup slack was approximately −7.41 ns. Timing closure and the on-board ProRes → HEVC → ProRes swap remain open. [Artifact hashes and routed timing](partial-reconfiguration.json)

| Persona region | ALMs needed | M20Ks | DSP blocks needed |
| --- | ---: | ---: | ---: |
| ProRes base | 61,611.1 | 148 | 130 |
| ProRes implementation | 62,003.2 | 148 | 130 |
| HEVC implementation | 6,502.0 | 132 | 4 |
| Reserved region capacity | 113,710 | 929 | 911 |
