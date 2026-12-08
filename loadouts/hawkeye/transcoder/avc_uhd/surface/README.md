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

The joined writer and scaler use disjoint 16 MiB slots so the next reconstructed picture can write while the older picture scales. The model shares data service between reads and writes, stalls each command and completion channel, and only exposes the DDR bytes written by the RTL. It blocked a start that reused the older picture's live slot. A younger write error retired after the older picture, even though the write error occurred first. The following same-instance retry matched both exact 1080p rasters and observed 115,644 accepted next-picture chunks while the older reader had bursts pending. Its two completion reports were 3,682,965 cycles apart, or 33.94 pictures/s at 125 MHz for the writer and scaler under this service profile. Decoder and encoder cycles are outside this interval. [Joined writer and scaler receipt](sony-i420-downscale.json)

Eight slice writers accept independent reconstruction streams and share one response-routed Bank A write port. The first two native rasters matched through all 388,800 writes each, including a same-instance retry after a single-slice error. The slower successful write and fence took 1,325,859 model cycles at a five-of-seven command schedule. The source manifest confirms the slice row boundaries in all 435 pictures. [Eight-writer replay](sony-i420-slice-writers.json)

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/surface/replay_i420_downscale.py \
  "$B_RTL_I420" "$P_RTL_I420" "$FRESH_OUTPUT" --verilator "$VERILATOR"
```

The presentation stage accepts the decoder's fenced surfaces in decode order and feeds the packed scaler in display order. The direct replay fed the first three original Sony RTL captures as AU0, AU1 and AU2. It returned AU1, AU2 and AU0 and preserved each signed PTS, DTS and 1,001-tick duration. A duplicate rank returned its own slot, and a failed middle write produced an ordered error without reading its slot. Three successful retirements matched every scaled sample under DDR and output stalls. [Presentation scaler receipt](sony-i420-presentation.json)

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/surface/replay_i420_presentation.py \
  "$AU0_RTL_I420" "$AU1_RTL_I420" "$AU2_RTL_I420" "$AU2_PROOF" "$FRESH_OUTPUT" \
  --au0-rtl-proof "$AU0_PROOF" --verilator "$VERILATOR"
```

The joined eight-writer pipeline passes completed surfaces to the display queue
and scaler only after every slice write response drains. It blocks out-of-window
pictures and duplicate live slots while accepting the next available slot. The
three native opening rasters reproduced all 9,331,200 1080p samples in display
order with the original timestamps. A middle-surface write error produced an
ordered failure with zero scaler reads for that slot. The same-instance retry
retired the last two pictures 2,138,903 modeled cycles apart at 125 MHz.
[Joined replay receipt](sony-i420-slice-pipeline.json)

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/surface/replay_i420_slice_pipeline.py \
  "$AU0_RTL_I420" "$AU1_RTL_I420" "$AU2_RTL_I420" "$FRESH_OUTPUT" --verilator "$VERILATOR"
```
