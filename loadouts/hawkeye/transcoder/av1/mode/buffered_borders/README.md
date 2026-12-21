# Shared-chroma AV1 with synchronous borders

`av1_camera_buffered_autoborders.sv` connects the verified shared-chroma tile to one synchronous predictor-border store per plane. The tile supplies leaf coordinates and a plane request. The stores generate the borders from accepted reconstruction, including the extended left edge in the clipped bottom row. The external interface supplies source pixels and drains tile bytes.

Six original Blackmagic frames passed with 36,720 matched generated borders, including 1,080 clipped-bottom cases. All 18,662,400 visible samples and 343,364 tile payload bytes matched the q120 reference. With the same deliberately unequal stalls the internal stores added 485 to 540 cycles per tile. The slowest complete tile took 3,254,216 cycles, equivalent to 38.41 fps at 125 MHz for two independent tiles before frame-source, packet or board overhead. [Camera replay](camera-buffered-autoborders-result.json)

| Mapped resource | External borders | Synchronous borders |
| --- | ---: | ---: |
| Estimated ALMs | 53,263 | 50,793 |
| Combinational ALUTs | 73,662 | 74,639 |
| Registers | 58,233 | 60,314 |
| Block RAM bits | 366,392 | 381,752 |
| Mapped DSP blocks | 210 | 210 |

Licensed Quartus Prime Pro 26.3 Build 114 completed two-thread standalone synthesis in 3 minutes 15 seconds, with zero errors and five warnings. The three edge stores added 15,360 block RAM bits. The ALM estimate fell after integrating the boundary, while the raw combinational and register counts rose. The additive P1 screen subtracts the 1,587-ALM legacy encoder from the 69,382-ALM fitted baseline and adds both 50,793-ALM tile estimates. It yields 169,381 of 183,590 ALMs, leaving 14,209 before source and packet logic or integrated packing. This is a synthesis estimate. [Mapped resource receipt](camera-buffered-autoborders-arria10-synthesis.json) · [Shared-chroma baseline](../buffered/camera-buffered-arria10-synthesis.json)

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/buffered_borders/test_av1_camera_buffered_autoborders.py \
  "$SCALER_NV12" "$CAMERA_REPLAY_DIRECTORY" "$BORDER_RUN" --verilator "$VERILATOR"
python3 loadouts/hawkeye/transcoder/av1/mode/buffered_borders/prepare_arria10_synthesis.py \
  "$PROJECT" --receipt "$BORDER_RUN/result.json"
cd "$PROJECT"
quartus_syn av1_camera_buffered_autoborders -c av1_camera_buffered_autoborders
```
