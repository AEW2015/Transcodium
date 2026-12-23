# J at 960 × 540 and 30 fps

The study measures encoder output and reconstruction fidelity over 90 consecutive pictures per clip. It uses the same source interval as the earlier extended 360p and 480p trials, with zero-based indices 405 through 494. The host converts each 1920 × 1080 I420 source picture to native 960 × 540 with Lanczos, then pads the 960 × 576 coded grid with 128. The FPGA design does no scaling.

## Scope

The simulation builds from 17 SystemVerilog files shared with J's physical map, listed in [the source receipt](build/sources.sha256). The two additional entries are the Verilator model of SP512K and the file list. The simulated path includes the 16-block source ring, AV1 transform, quantization, skip syntax, rate control, entropy encoder and complete in-place reference store. All prediction, reconstruction and read-before-overwrite behavior execute in RTL.

The driver follows B's binary tile framing. It presents one source word whenever the ring is ready and observes the replacement stream. It has no predictor, no reconstructed reference input and no access to the FPGA. Direct source delivery omits the PCIe requester, transport padding, command handling and a camera. Core cycles therefore cannot estimate hardware service latency. The [schedule control](check_schedule.py) separately compares the first five pictures of scene 01 against the full J requester, using its own earlier source interval.

## Checks and scores

- The AV1 adapter wraps the entropy tile from RTL. The file size includes all OBU headers. The encoder uses Q160, a 3,269-byte tile budget and a key every 30 pictures. For 90 pictures the scorer examines all 61 overlapping 30-picture windows.
- Both libdav1d and libaom decode uncropped pictures. Repacking the decoder pixels into Morton-order records must recreate all 587,520 replacement bytes per picture, including the border, chroma and 14 padding bytes per block. Each decoder must pass this comparison independently.
- Common-raster VMAF and float SSIM use visible decoded pixels, cropped at the top left and scaled to 1920 × 1080 with bicubic filtering. The reference is the original 1080p source segment. Native results use the 960 × 540 encoder input as the reference. Both use libvmaf model v0.6.1 with all pictures scored in presentation order.
- These quality scores exclude any deadline model. The [summary](results/summary.csv) and per-scene stream traces identify input hashes, exact packet sizes, visible-quality metrics and encoded stream hashes.

## Reproduce

Run in this directory on the local study machine. The build compiles a Verilator-only model under a one-CPU, 460 MiB limit. Each replay and scoring stage runs at nice 15, serially.

```bash
./build.sh
./run.sh 01 16 02 03 04
```

The build reads J's mapped source files. The scripts write only here. A cached encode requires a matching simulator digest. The summary accumulates completed scenes.

## Interpretation

In the five-picture control, none of the direct packets or replacement images matched the paced requester byte for byte. Both runs used identical raw inputs. The largest size difference was only two bytes. The direct simulation changes when the source becomes available to the adaptive rate controller. Use these results as a quality experiment for the mapped coding modules and their actual storage, separate from the full-requester evidence.

The scene 16 replay resumed at the independent key at picture 60 after an interrupted job. All 90 packets and both decodes were checked together. [The audit](audit.py) verifies the archives against J's map input receipt, packet assembly, stored record digests and bitrate accounting, then writes [pooled scores](results/receipt.json). Window counts exclude transitions between clips.
