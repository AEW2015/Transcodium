# Reference paths for the matched 480p comparison

[On-chip storage](onchip.png) covers E with co-located prediction and F with a nine-position search. [Board LPDDR4](lpddr4.png) covers K and H with the same two prediction choices. Open the [on-chip SVG](onchip.svg) or [LPDDR4 SVG](lpddr4.svg) to edit. The [on-chip PDF](onchip.pdf) and [LPDDR4 PDF](lpddr4.pdf) retain vector text.

These are functional RTL drawings. The outlines show signal paths and the FPGA boundary. Box area has no utilization scale. The layout and burst counts use 854 × 480 active pixels, 896 × 512 coded pixels and a 272-byte LAST record per coded block. SAD means sum of absolute differences. SDP denotes the source ring's simple dual-port read and write interfaces.

Traffic is calculated for one key and 29 inter pictures per second. On-chip paths transfer 30 writes and 29 reads of one LAST picture. LPDDR4 adds 30 full verification reads. Local motion-cache access, protocol overhead, memory training and refresh are excluded. The LPDDR4 bus and clock labels describe the staged physical interface. The requester simulation uses a behavioral AXI responder.

Run `python3 -B draw.py` with the exact E, F, K and H map inputs and the local fpga-diagrams renderer. The script verifies geometry, traffic counts and the APB period on the two LPDDR4 route 63 images, then records the inspected sources and output digests in [manifest.json](manifest.json).
