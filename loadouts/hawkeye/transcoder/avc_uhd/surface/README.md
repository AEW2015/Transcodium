# Sony I420 surface store and downscaler

The store accepts the reconstruction worker's twelve ordered chunks for each macroblock. It repacks four 8×8 luma chunks and eight 4×4 chroma chunks into aligned 256-bit writes. A band holds sixteen complete luma rows and eight rows of each chroma plane. It uses eight 32-bit memory lanes with one write port per lane.

The writer holds AW and W independently through backpressure and limits pending responses to eight. The surface handle and base publish only after every write response retires. A malformed chunk or bad response returns an error. An already offered write pair is drained before a fault can retire.

The proof feeds the captured [Sony B raster](../syntax/inter_first/b_same_instance_picture/README.md) and [packed Sony P raster](../syntax/inter_first/p_native_packed_credits/README.md) through the store. Each successful model writes all 388,800 aligned beats and matches all 12,441,600 visible bytes. The B surface took 2,851,606 cycles with immediate memory service. The P surface took 3,454,846 cycles under AW, W, B, and input stalls. A write fault drained eight outstanding responses and the same RTL instance subsequently stored the P surface exactly. [Surface store replay](sony-i420-store.json)

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/surface/replay_i420_store.py \
  "$B_RTL_I420" "$P_RTL_I420" "$FRESH_OUTPUT" --verilator "$VERILATOR"
```

These timings cover the writer from available reconstruction chunks through the memory fence. Full-pipeline cadence also includes the decoder, surface reads, scaling, encoding, and PCIe.

The reader accepts the fenced UHD I420 surface and preserves its lease until the final read response and final scaled sample retire. It issues up to four eight-beat bursts and feeds the packed 2×2 box scaler. A read error drains the outstanding requests before returning the surface error. Consumers must treat any earlier samples from that surface as provisional until the fence succeeds.

The direct reader replay matched every one of the 3,110,400 1080p I420 samples on both native rasters. The B surface took 1,555,687 cycles with immediate memory service. The P surface took 2,138,904 cycles with DDR and downstream stalls. The model checked all 48,600 read bursts and rejected a misaligned input. A failed read drained the four-credit queue, and the same instance then produced the complete, exact P output. The resulting hashes match the earlier independent RTL scaler captures for both encoders. [Fenced scaler replay](sony-i420-scale.json)

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/surface/replay_i420_scale.py \
  "$B_RTL_I420" "$P_RTL_I420" "$FRESH_OUTPUT" --verilator "$VERILATOR"
```
