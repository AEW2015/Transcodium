# R1761 seed 37 extended hardware characterization

Farm processed compressed 3840 × 2160 ProRes 422 LT inputs with the FPGA
and returned 1920 × 1080 HEVC. Host work included packet preloading,
DRAM transfer, digest verification and independent output decoding.

| Test | Pictures | Capture FPS | Wall FPS |
| --- | ---: | ---: | ---: |
| Repeated verified panel | 512 | 272.95 | 272.59 |
| Blackmagic camera, unique | 135 | 281.08 | 279.44 |
| Big Buck Bunny, unique | 900 | 283.05 | 282.71 |
| Camera and Bunny twice, one continuous stream | 2070 | 287.14 | 287.01 |

All 512 repeated panel output hashes matched known references. Each full
unique clip matched eight independent RTL samples and passed strict
FFmpeg decode for every picture. The 2070-picture replay matched every
packet SHA-256 from the initial full captures and took 7.20899 s from
capture start to final packet, covering about 69 seconds of source material.
Each trial used a peak of six concurrent pictures. All measured rates
fell below 300 FPS.

Tickets c656a56226794b0c, 13831b10a9c445fe, 35a42e97c20447e9 and
9baed5a2c5354261 each finished with guard exit 0. Final stream state had
3889 accepted and completed pictures after six opens, no occupied slots,
error flags, stream owner, PCI bus mastering or temporary device ACL.
The FPGA remained in SRAM and Farm was neither rebooted nor reprogrammed.
