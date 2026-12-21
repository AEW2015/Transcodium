# HawkEye diagnostic projects

[Common PR V13 and V14 multi-revision source](common-pr/README.md) · [Build and test entry points](../tests/README.md)

Seven 1080p diagnostic projects exercised on HawkEye PCB 5B23 share the host mailbox, DDR adapters and board support. The manifests pin the common sources, route-specific RTL, external Quartus assets and original fitted image for each route. [ProRes to HEVC manifest](prores-hevc-1080p/manifest.json) · [ProRes to AVC manifest](prores-avc-1080p/manifest.json) · [ProRes to AV1 manifest](prores-av1-1080p/manifest.json) · [HEVC to AV1 manifest](hevc-av1-1080p/manifest.json) · [AVC to AV1 manifest](avc-av1-1080p/manifest.json) · [AVC to AVC manifest](avc-avc-1080p/manifest.json) · [AVC to HEVC manifest](avc-hevc-1080p/manifest.json)

The 16-credit HEVC to AV1 profile reproduces the project used for the 40.90 fps short BAR0 replay. It shares the baseline source set and assignment order and changes the top-level base identity, Bank A write batch and decoder surface write credits. [16-credit manifest](hevc-av1-1080p-credits16/manifest.json) · [Board receipt](../../../benchmarks/hawkeye/physical-hevc-av1-1080-credits16-bar0.json)

The 1080p HEVC to AV1 native duplex profile packages the composed two-slot source, including the Bank A command storage and write bounds, H2C Completion indexing and AV1 range-operand register changes. Its 24-picture 32 Hz RTL replay matched independent decoder bytes and all 72 events from archived fitted-parent model `8da81c1f…`. The portable candidate has source and model evidence. Routed timing and physical replay remain qualification steps. [Native duplex manifest](hevc-av1-1080p-native-duplex/manifest.json) · [Model comparison](hevc-av1-1080p-native-duplex/model-comparison.json)

The 1080p ProRes to AV1 native duplex profile packages P1 `f80e99ca…` with the two-slot codec and native PCIe payload path. The RTL replay stages the successor descriptor before polling readiness, matching the fixed Linux runner. All 72 high-detail outputs matched both independent AV1 decoders, with **39.913 fps** first to last and **41.387 ms** worst latency. The image assembled and still has Bank A setup, PCIe setup and SFP hold violations. [Native ProRes manifest](prores-av1-1080p-native-duplex/manifest.json) · [72-picture RTL receipt](../../../benchmarks/hawkeye/prores-av1-1080-native-40hz-72-rtl.json) · [Routed fit](../../../benchmarks/hawkeye/prores-av1-1080-native-p16-owner-writer-fit.json)

The 1080p ProRes to AVC native duplex profile queues Bank A reader addresses, buffers ProRes row writer input and places the PCIe RX error capture at a site measured in the matching application wrapper. Twelve mixed-camera outputs matched exactly in the 32 Hz model. Worst host latency was **48.028 ms** with zero 50 ms misses. The DDR fault case drained outstanding writes and recovered exact output on the same slot. [Native ProRes to AVC manifest](prores-avc-1080p-native-duplex/manifest.json) · [Matched cadence and fault results](prores-avc-1080p-native-duplex/model-comparison.json)

The latest fitted ProRes to AV1 native PIO-offer and HEVC to AV1 native PHY-launch images have their own exact source profiles. Their archived fits and model results are pinned in the manifests. Both source trees passed whole-top elaboration after relocation. [Native PIO-offer manifest](prores-av1-1080p-native-pio-offer/manifest.json) · [Native PHY-launch manifest](hevc-av1-1080p-native-phy-launch/manifest.json)

The ProRes read-head candidate caches the oldest AXI read ID and burst length for each client and targets PCIe RX bit 105 placement. The HEVC transmit and write-credit candidate separates native transmit payload selection from issue and reuses a full write queue's credit after retirement. Both candidates preserve their respective 24 exact modeled pictures, all 72 event timestamps and both stock-decoder reconstructions. The receipts tie the model sources to the sealed fit inputs. [ProRes timing candidate](prores-av1-1080p-native-read-head/model-comparison.json) · [HEVC timing candidate](hevc-av1-1080p-native-tx-credits/model-comparison.json)

The ProRes link/PIO V2 follow-up places the PCIe link capture and isolates the wide PIO read reply. It also reuses the accepted H2C request length for completion validation. The 24-picture board-top model matched the read-head source on encoded bytes, both stock decoders and all 72 events. The routed image missed PCIe and Bank A setup. [V2 source manifest](prores-av1-1080p-native-link-pio-v2/manifest.json) · [V2 model receipt](prores-av1-1080p-native-link-pio-v2/model-comparison.json) · [V2 routed timing](../../../benchmarks/hawkeye/prores-av1-1080-native-link-pio-v2-fit.json)

ProRes V3 captures local and external BAR replies separately and records the Bank A write ID on the address handshake. The 24-picture model matched V2 on encoded bytes, both decoders and all 72 events. Directed tests cover 1,048 BAR completions and a full Bank A write queue with a replacement AW accepted ahead of W. [V3 source manifest](prores-av1-1080p-native-bar-write-id-v3/manifest.json) · [V3 model receipt](prores-av1-1080p-native-bar-write-id-v3/model-comparison.json)

ProRes V4 separates DDR comparison capture from response qualification and updates four PCIe register placements. The directed test matched 910 interface cycles, and the 24-picture model kept both reconstruction hashes and all 72 timestamps. [V4 source manifest](prores-av1-1080p-native-readback-verify-v4/manifest.json) · [V4 model receipt](prores-av1-1080p-native-readback-verify-v4/model-comparison.json)

ProRes V5 registers the write address comparisons when the AW handshake accepts the address. It also uses the tested eight-bit LEVEL lookup and updates the PCIe link capture site. The native replay preserved all 24 outputs, both decoders and every transport timestamp. [V5 source manifest](prores-av1-1080p-native-write-admission-v5/manifest.json) · [V5 model receipt](prores-av1-1080p-native-write-admission-v5/model-comparison.json)

ProRes V6 checks the write range from the captured address and keeps the duplicate match at AW admission. The native model matched all 24 outputs, both decoders and every transport timestamp. [V6 source manifest](prores-av1-1080p-native-write-range-v6/manifest.json) · [V6 model receipt](prores-av1-1080p-native-write-range-v6/model-comparison.json)

HEVC V5 separates PCIe link qualification from packet data selection and captures the stable Bank A PIO request before grant. The 24-picture model matched V4 on encoded output, both decoder hashes and all 72 events. The directed tests cover link loss before admission and during transfers, output lease retirement, and blocked or reset PIO requests. [V5 source manifest](hevc-av1-1080p-native-lease-address-v5/manifest.json) · [V5 model receipt](hevc-av1-1080p-native-lease-address-v5/model-comparison.json)

The native 1080p P4–P7 profiles preserve the latest model-verified board sources. P4 ProRes to HEVC and P6/P7 AVC to AVC/HEVC compose the single-bank receive cuts with 256-byte H2C requests, eight-beat C2H memory reads, and 16 egress writes. P5 AVC to AV1 includes the guarded P-skip reference path, AV1 writer stage, and Bank A and C2H timing changes. The models matched 12 outputs per PCM route and 24 mixed AVC-to-AV1 outputs at an offered 32 Hz, with zero 50 ms misses. Routed timing and physical cadence remain open. [P4 manifest](prores-hevc-1080p-native-duplex/manifest.json) · [P5 manifest](avc-av1-1080p-native-duplex/manifest.json) · [P6 manifest](avc-avc-1080p-native-duplex/manifest.json) · [P7 manifest](avc-hevc-1080p-native-duplex/manifest.json) · [P4 model](../../../benchmarks/hawkeye/prores-hevc-1080-native-read-cuts-rtl.json) · [P5 model](../../../benchmarks/hawkeye/avc-av1-1080-p-skip-timing-cuts-rtl.json) · [P6/P7 models](../../../benchmarks/hawkeye/avc-pcm-1080-native-read-cuts-rtl.json)

The packed HEVC to AVC 1080p profile pins the wide decoder and 16 outstanding reference reads. The fitted diagnostic image identified the expected persona and its first access-unit upload stopped at a rejected BAR0 DDR write. [Packed HEVC to AVC manifest](hevc-avc-1080p-packed16-ref16/manifest.json) · [Board receipt](../../../benchmarks/hawkeye/physical-hevc-avc-1080-packed16-ref16-bar0.json)

The registered HEVC to AVC 1080p profile uses the same codec and 16-entry write pool with registered native EMIF launches, read returns, and verification inputs. Its BAR0 replay stopped at the first access-unit upload. [Registered HEVC to AVC manifest](hevc-avc-1080p-registered16/manifest.json) · [Board receipt](../../../benchmarks/hawkeye/physical-hevc-avc-1080-registered16-bar0.json)

The HEVC input 1080p transport controls use the 1440p profiles' eight-entry Bank A write configuration with the packed 1080p codecs. BAR0 uploads completed and first-picture Annex B framing returned `0x97` on AVC output and `0x9f` on HEVC output. [HEVC to AVC transport manifest](hevc-avc-1080p-transport-1440/manifest.json) · [HEVC to HEVC transport manifest](hevc-hevc-1080p-transport-1440/manifest.json) · [HEVC output board receipt](../../../benchmarks/hawkeye/physical-hevc-hevc-1080-transport-1440-bar0.json)

The native 1080p P8 and P9 profiles combine the registered packed HEVC decoder with the two-slot native PCIe PCM transport. Bank A reserves 16 writes in both the native bridge and the arbiter. The exact board-top models matched all 24 outputs per route at an offered 32 Hz using eight synthetic, closed HEVC I/P/P groups. Peak backlog was two with zero 50 ms deadline misses. The fixed firmware and reviewed host module are separate recipe inputs for physical replay. Routed timing and sustained board cadence remain open. [P8 manifest](hevc-avc-1080p-native-duplex/manifest.json) · [P9 manifest](hevc-hevc-1080p-native-duplex/manifest.json) · [Fixed 24-output model and host evidence](../../../benchmarks/hawkeye/hevc-pcm-1080-native-duplex-rtl.json)

The HEVC to AVC first-access-unit profile adds read-only snapshots of DDR write verification and codec scratch reads to the eight-entry transport. The snapshots carry the frame tag, word and line counts, rolling signatures and exact prefix and tail bytes. [First-access-unit trace manifest](hevc-avc-1080p-first-au-trace/manifest.json)

The HEVC to AVC first-invalid profile adds six read-only words to the write-verification snapshot at virtual JTAG instance 21. Register `0x2c` identifies the added layout. Registers `0x2d` through `0x31` hold the first invalid decision, expected and observed offsets, observed and expected byte masks, and native verification metadata. The model passed clean writes and distinguished duplicate records, wrong byte masks and wrong addresses. The routed diagnostic image missed application and internal observer timing. [First-invalid trace manifest](hevc-avc-1080p-first-invalid/manifest.json) · [Bounded Bank A model](hevc-avc-1080p-first-invalid/model-comparison.json) · [First-invalid timing](../../../benchmarks/hawkeye/hevc-avc-1080-first-invalid-fit.json)

The CSR relay sibling adds two registered cycles to instance 21. The matched scan replay verified all 61 instance-21 replies and 56 controls across instances 22 and 23. Both passive observation cuts and the CSR relay have separate four-corner audits for a routed build. [CSR relay manifest](hevc-avc-1080p-first-invalid-csr-relay/manifest.json) · [Replay and timing audit files](hevc-avc-1080p-first-invalid-csr-relay/)

The 1440p AVC recipe takes native 2560 × 1440 I_PCM input. The 1440p ProRes and HEVC recipes scale UHD input by 3:2. All three use the same pinned AV1 coefficient ROM bytes at the paths specified by their archived designs. [1440p AVC manifest](avc-av1-1440p/manifest.json) · [1440p ProRes manifest](prores-av1-1440p/manifest.json) · [1440p HEVC manifest](hevc-av1-1440p/manifest.json)

The 1440p ProRes to HEVC I_PCM recipe scales UHD camera input by 3:2 and uses pinned HEVC header and prefix ROMs. The original fitted image matched six distinct outputs over BAR0. [1440p ProRes to HEVC manifest](prores-hevc-1440p/manifest.json)

The 1440p AVC to AVC I_PCM recipe re-encodes native 2560 × 1440 pictures. The original fitted image matched six distinct outputs over BAR0. [1440p AVC to AVC manifest](avc-avc-1440p/manifest.json)

The 1440p AVC to HEVC I_PCM recipe re-encodes native 2560 × 1440 AVC input and shares the HEVC header and prefix ROMs used by the 1440p ProRes to HEVC recipe. The original fitted image matched six distinct outputs over BAR0. [1440p AVC to HEVC manifest](avc-hevc-1440p/manifest.json)

The 1440p ProRes to AVC profile pins the standalone image with registered native EMIF write commands and responses. It reuses the original six-picture AVC I_PCM fixture with an independently recorded fit identity. [1440p ProRes to AVC manifest](prores-avc-1440p-registered-write-fence/manifest.json) · [Registered write fence fit receipt](../../../benchmarks/hawkeye/prores-avc-1440-write-fence-fit.json) · [Fixed fixture association](../../../benchmarks/hawkeye/prores-avc-1440-write-fence-association.json)

The 1440p HEVC input recipes scale UHD Main-profile pictures by 3:2 and produce AVC or HEVC I_PCM. Both fitted images matched 18 complete outputs over BAR0. [1440p HEVC to AVC manifest](hevc-avc-1440p/manifest.json) · [1440p HEVC to HEVC manifest](hevc-hevc-1440p/manifest.json) · [HEVC to AVC receipt](../../../benchmarks/hawkeye/physical-hevc-avc-1440-bar0.json) · [HEVC to HEVC receipt](../../../benchmarks/hawkeye/physical-hevc-hevc-1440-bar0.json)

The native UHD recipes retain a 3840 × 2160 raster. The original ProRes image matched six AV1 outputs over BAR0, and the original HEVC image matched 24 over JTAG. Both recipes pin the AV1 coefficient tables through the shared encoder RTL. [UHD ProRes manifest](prores-av1-uhd/manifest.json) · [UHD HEVC manifest](hevc-av1-uhd/manifest.json)

The eight-sample ProRes to UHD AV1 profile matches the same six outputs and reduces the mean physical codec fence from 57.812 to 45.372 ms. It retains the original Quartus assignment order and pins its six changed files. [Eight-sample UHD manifest](prores-av1-uhd-p8/manifest.json) · [Board receipt](../../../benchmarks/hawkeye/physical-prores-av1-uhd-p8-bar0.json)

The eight-sample HEVC to UHD AV1 profile matches the same 24 outputs and reduces the mean physical codec fence from 73.50 to 60.50 ms. It retains the original assignment order and pins its seven changed files. [Eight-sample UHD HEVC manifest](hevc-av1-uhd-p8/manifest.json) · [Board receipt](../../../benchmarks/hawkeye/physical-hevc-av1-uhd-p8-jtag.json)

The native single-slot UHD HEVC to AV1 profile pins the 16-byte decoder and the P2 timing changes. It matched all 24 outputs from eight distinct source pictures in a 15 Hz RTL replay, with **41.986 ms** worst release to acknowledgement and peak backlog one. Both independent decoders matched. [Native UHD HEVC manifest](hevc-av1-uhd-native-single/manifest.json) · [Model comparison](hevc-av1-uhd-native-single/model-comparison.json)

Generate the board support projects with Quartus Prime Pro 26.3 build 114 and the pinned HawkEye submodule.

```sh
git submodule update --init boards/arria10-hawkeye-20g-48
board=$(git rev-parse --show-toplevel)/boards/arria10-hawkeye-20g-48
"$board/scripts/prepare.sh" pcie-native-sg
"$board/scripts/prepare.sh" sfp
"$board/scripts/prepare.sh" ddr4-1600
```

Create an asset directory with symlinks named as shown below. Point each QIP symlink at the generated file within its complete project tree. The script uses the resolved location so Quartus can load the QIP’s relative dependencies. Digests are recorded in the [project manifest](prores-hevc-1080p/manifest.json).

| Asset names | Origin |
| --- | --- |
| `native_hip.qip` | Native PCIe scatter-gather project |
| `loopback_reset.qip`, `loopback_phy.qip`, `loopback_atx.qip` | SFP fabric project with the Gck0 156.25 MHz variant |
| `memory_ref_iopll.qip`, `ed_bank_a_bank_b_emif.qip`, `ed_synth_bank_b_emif.qip` | Dual-bank DDR4-1600 project |
| `altera_reset_synchronizer.v`, `altera_std_synchronizer_nocut.v` | Matching Quartus simulation support sources |

Run the preparation script with Python 3.11 or newer. It checks every configured source digest before writing a fresh project directory. The default profile is `prores-hevc-1080p`. Use a separate output directory for each profile.

```sh
python3 prepare.py "$ASSET_DIRECTORY" "$HEVC_BUILD_DIRECTORY"
python3 prepare.py --profile prores-avc-1080p "$ASSET_DIRECTORY" "$AVC_BUILD_DIRECTORY"
python3 prepare.py --profile prores-av1-1080p "$ASSET_DIRECTORY" "$PRORES_AV1_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p "$ASSET_DIRECTORY" "$HEVC_AV1_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p-credits16 "$ASSET_DIRECTORY" "$HEVC_AV1_CREDITS16_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p-native-duplex "$ASSET_DIRECTORY" "$HEVC_AV1_NATIVE_DUPLEX_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p-native-lease-address-v3 "$ASSET_DIRECTORY" "$HEVC_AV1_NATIVE_V3_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p-native-lease-address-v4 "$ASSET_DIRECTORY" "$HEVC_AV1_NATIVE_V4_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p-native-lease-address-v5 "$ASSET_DIRECTORY" "$HEVC_AV1_NATIVE_V5_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p-native-lease-address-v6 "$ASSET_DIRECTORY" "$HEVC_AV1_NATIVE_V6_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p-native-lease-address-v6-no-alias-regions "$ASSET_DIRECTORY" "$HEVC_AV1_NATIVE_V6_RECOVERY_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p-native-lease-address-v6-baseline-optimizer "$ASSET_DIRECTORY" "$HEVC_AV1_NATIVE_V6_BASELINE_OPTIMIZER_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p-native-lease-address-v6-residual-pcie "$ASSET_DIRECTORY" "$HEVC_AV1_NATIVE_V6_RESIDUAL_PCIE_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p-native-lease-address-v6-aw-link "$ASSET_DIRECTORY" "$HEVC_AV1_NATIVE_V6_AW_LINK_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p-native-lease-address-v6-aw-link-residual-placement "$ASSET_DIRECTORY" "$HEVC_AV1_NATIVE_V6_PLACEMENT_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p-native-lease-address-v6-aw-link-residual-placement-rx29-valid "$ASSET_DIRECTORY" "$HEVC_AV1_NATIVE_V6_RX29_VALID_BUILD_DIRECTORY"
python3 prepare.py --profile prores-av1-1080p-native-duplex "$ASSET_DIRECTORY" "$PRORES_AV1_NATIVE_DUPLEX_BUILD_DIRECTORY"
python3 prepare.py --profile prores-avc-1080p-native-duplex "$ASSET_DIRECTORY" "$PRORES_AVC_NATIVE_DUPLEX_BUILD_DIRECTORY"
python3 prepare.py --profile prores-av1-1080p-native-pio-offer "$ASSET_DIRECTORY" "$PRORES_AV1_NATIVE_PIO_OFFER_BUILD_DIRECTORY"
python3 prepare.py --profile prores-av1-1080p-native-link-pio-v2 "$ASSET_DIRECTORY" "$PRORES_AV1_NATIVE_LINK_PIO_V2_BUILD_DIRECTORY"
python3 prepare.py --profile prores-av1-1080p-native-bar-write-id-v3 "$ASSET_DIRECTORY" "$PRORES_AV1_NATIVE_BAR_WRITE_ID_V3_BUILD_DIRECTORY"
python3 prepare.py --profile prores-av1-1080p-native-readback-verify-v4 "$ASSET_DIRECTORY" "$PRORES_AV1_NATIVE_READBACK_VERIFY_V4_BUILD_DIRECTORY"
python3 prepare.py --profile prores-av1-1080p-native-write-admission-v5 "$ASSET_DIRECTORY" "$PRORES_AV1_NATIVE_WRITE_ADMISSION_V5_BUILD_DIRECTORY"
python3 prepare.py --profile prores-av1-1080p-native-write-range-v6 "$ASSET_DIRECTORY" "$PRORES_AV1_NATIVE_WRITE_RANGE_V6_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1080p-native-phy-launch "$ASSET_DIRECTORY" "$HEVC_AV1_NATIVE_PHY_LAUNCH_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-avc-1080p-packed16-ref16 "$ASSET_DIRECTORY" "$HEVC_AVC_PACKED16_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-avc-1080p-registered16 "$ASSET_DIRECTORY" "$HEVC_AVC_REGISTERED_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-avc-1080p-transport-1440 "$ASSET_DIRECTORY" "$HEVC_AVC_1080_TRANSPORT_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-hevc-1080p-transport-1440 "$ASSET_DIRECTORY" "$HEVC_HEVC_1080_TRANSPORT_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-avc-1080p-native-duplex "$ASSET_DIRECTORY" "$HEVC_AVC_NATIVE_DUPLEX_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-hevc-1080p-native-duplex "$ASSET_DIRECTORY" "$HEVC_HEVC_NATIVE_DUPLEX_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-avc-1080p-first-au-trace "$ASSET_DIRECTORY" "$HEVC_AVC_1080_TRACE_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-avc-1080p-first-invalid "$ASSET_DIRECTORY" "$HEVC_AVC_1080_FIRST_INVALID_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-avc-1080p-first-invalid-csr-relay "$ASSET_DIRECTORY" "$HEVC_AVC_1080_CSR_RELAY_BUILD_DIRECTORY"
python3 prepare.py --profile avc-av1-1080p "$ASSET_DIRECTORY" "$AVC_AV1_BUILD_DIRECTORY"
python3 prepare.py --profile avc-avc-1080p "$ASSET_DIRECTORY" "$AVC_AVC_BUILD_DIRECTORY"
python3 prepare.py --profile avc-hevc-1080p "$ASSET_DIRECTORY" "$AVC_HEVC_BUILD_DIRECTORY"
python3 prepare.py --profile prores-hevc-1080p-native-duplex "$ASSET_DIRECTORY" "$PRORES_HEVC_NATIVE_DUPLEX_BUILD_DIRECTORY"
python3 prepare.py --profile avc-av1-1080p-native-duplex "$ASSET_DIRECTORY" "$AVC_AV1_NATIVE_DUPLEX_BUILD_DIRECTORY"
python3 prepare.py --profile avc-avc-1080p-native-duplex "$ASSET_DIRECTORY" "$AVC_AVC_NATIVE_DUPLEX_BUILD_DIRECTORY"
python3 prepare.py --profile avc-hevc-1080p-native-duplex "$ASSET_DIRECTORY" "$AVC_HEVC_NATIVE_DUPLEX_BUILD_DIRECTORY"
python3 prepare.py --profile avc-av1-1440p "$ASSET_DIRECTORY" "$AVC_AV1_1440_BUILD_DIRECTORY"
python3 prepare.py --profile prores-av1-1440p "$ASSET_DIRECTORY" "$PRORES_AV1_1440_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-1440p "$ASSET_DIRECTORY" "$HEVC_AV1_1440_BUILD_DIRECTORY"
python3 prepare.py --profile prores-avc-1440p-registered-write-fence "$ASSET_DIRECTORY" "$PRORES_AVC_1440_BUILD_DIRECTORY"
python3 prepare.py --profile prores-hevc-1440p "$ASSET_DIRECTORY" "$PRORES_HEVC_1440_BUILD_DIRECTORY"
python3 prepare.py --profile avc-avc-1440p "$ASSET_DIRECTORY" "$AVC_AVC_1440_BUILD_DIRECTORY"
python3 prepare.py --profile avc-hevc-1440p "$ASSET_DIRECTORY" "$AVC_HEVC_1440_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-avc-1440p "$ASSET_DIRECTORY" "$HEVC_AVC_1440_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-hevc-1440p "$ASSET_DIRECTORY" "$HEVC_HEVC_1440_BUILD_DIRECTORY"
python3 prepare.py --profile prores-av1-uhd "$ASSET_DIRECTORY" "$PRORES_AV1_UHD_BUILD_DIRECTORY"
python3 prepare.py --profile prores-av1-uhd-p8 "$ASSET_DIRECTORY" "$PRORES_AV1_UHD_P8_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-uhd "$ASSET_DIRECTORY" "$HEVC_AV1_UHD_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-uhd-p8 "$ASSET_DIRECTORY" "$HEVC_AV1_UHD_P8_BUILD_DIRECTORY"
python3 prepare.py --profile hevc-av1-uhd-native-single "$ASSET_DIRECTORY" "$HEVC_AV1_UHD_NATIVE_BUILD_DIRECTORY"

# Compile from a generated directory.
cd "$AVC_BUILD_DIRECTORY"
quartus_sh --flow compile hawkeye_prores_av1_fit -c hawkeye_prores_av1_fit
```

All thirty-three relocated flat source trees passed board-top elaboration and matched their original assignment order. Direct input hashes match the sealed project sources except for one 1080p AVC to AVC source. That source uses project-relative literals for two ROMs in the disabled HEVC generate branch, and its manifest records both hashes. The 1080p AVC to HEVC recipe uses the same relative paths and includes the active ROMs. The 1440p AVC to AVC source already uses project-relative literals in its disabled HEVC branch. The ProRes to AVC recipe carries two inactive HEVC ROM files from the common source manifest.

| Original fitted image | Exact outputs | Worst setup slack | Worst hold slack |
| --- | ---: | ---: | ---: |
| [ProRes to HEVC I_PCM](../../../benchmarks/hawkeye/physical-prores-hevc-bar0.json) | 6 | −2.948 ns | −1.028 ns |
| [ProRes to AVC I_PCM](../../../benchmarks/hawkeye/physical-prores-avc-bar0.json) | 6 | −2.648 ns | −1.029 ns |
| [ProRes to AV1](../../../benchmarks/hawkeye/physical-retimed-bar0.json) | 6 | −0.814 ns | +0.015 ns |
| [HEVC to AV1](../../../benchmarks/hawkeye/physical-hevc-av1-1080-24-bar0.json) | 24 | −1.995 ns | −1.048 ns |
| [HEVC to AV1 with 16 write credits](../../../benchmarks/hawkeye/physical-hevc-av1-1080-credits16-bar0.json) | 24 | −2.452 ns | −1.045 ns |
| [AVC to AV1](../../../benchmarks/hawkeye/physical-avc-av1-bar0.json) | 7 | −2.509 ns | −1.044 ns |
| [AVC to AVC I_PCM](../../../benchmarks/hawkeye/physical-avc-avc-bar0.json) | 6 | −2.850 ns | −1.063 ns |
| [AVC to HEVC I_PCM](../../../benchmarks/hawkeye/physical-avc-hevc-bar0.json) | 6 | −3.039 ns | −1.057 ns |
| [AVC to AV1 at 1440p](../../../benchmarks/hawkeye/physical-avc-av1-1440-bar0.json) | 6 | −2.409 ns | −1.045 ns |
| [ProRes to AV1 at 1440p](../../../benchmarks/hawkeye/physical-prores-av1-1440-bar0.json) | 6 | −4.770 ns | +0.015 ns |
| [HEVC to AV1 at 1440p](../../../benchmarks/hawkeye/physical-hevc-wide-jtag.json) | 24 | −3.390 ns | −1.043 ns |
| [ProRes to HEVC I_PCM at 1440p](prores-hevc-1440p/manifest.json) | 6 | −4.580 ns | −1.051 ns |
| [AVC to AVC I_PCM at 1440p](avc-avc-1440p/manifest.json) | 6 | −2.343 ns | −1.044 ns |
| [AVC to HEVC I_PCM at 1440p](avc-hevc-1440p/manifest.json) | 6 | −2.446 ns | −1.028 ns |
| [ProRes to AV1 at native UHD](../../../benchmarks/hawkeye/physical-prores-av1-uhd-bar0.json) | 6 | −4.900 ns | +0.015 ns |
| [Eight-sample ProRes to AV1 at native UHD](../../../benchmarks/hawkeye/physical-prores-av1-uhd-p8-bar0.json) | 6 | −4.872 ns | +0.015 ns |
| [HEVC to AV1 at native UHD](../../../benchmarks/hawkeye/physical-hevc-wide-jtag.json) | 24 | −3.342 ns | −1.054 ns |
| [Eight-sample HEVC to AV1 at native UHD](../../../benchmarks/hawkeye/physical-hevc-av1-uhd-p8-jtag.json) | 24 | −3.288 ns | −1.056 ns |

Clean-clone fits still need routed timing reports. [Host replay](../README.md) · [Hardware acceptance plan](../../../docs/hawkeye-hardware-demo-plan.md)
