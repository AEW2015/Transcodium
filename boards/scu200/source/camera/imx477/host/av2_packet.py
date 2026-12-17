"""AV2 v1.0.0 Annex B framing for one FPGA-coded tile per picture.

The input starts at the first arithmetic byte and includes the final entropy
termination bits. No tile syntax, prediction, or coefficient data are added.
"""
from functools import lru_cache

QINDEX = 80
MOTION_INTER_QINDEX = 128
GOP_LIMIT = 120
WIDTH = 1920
CODED_HEIGHT = 1088
HEIGHT = 1080


def _uvlc(value: int) -> str:
    bits = f"{value + 1:b}"
    return "0" * (len(bits) - 1) + bits


def _align(bits: str) -> bytes:
    bits += "0" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def _obu(kind: int, payload: bytes) -> bytes:
    # Annex B.2 counts the OBU header but excludes the LEB128 size itself.
    length = len(payload) + 1
    prefix = bytearray()
    while length >= 128:
        prefix.append(128 | (length & 127))
        length >>= 7
    prefix.extend((length, kind << 2))  # §5.2.2, no extension, temporal id 0
    return bytes(prefix) + payload


def _sequence(*, ac=False) -> bytes:
    level = 7 if ac else 4
    bits = (
        "1" "00000" "0" f"{level:05b}" "1"  # profile 0, video, High tier
        "1" "010"                     # 4:2:0, bit_depth_idc 1 (8-bit)
        "000" "0" "00" "000" "1"    # no LCR, one layer, monotonic output
        "1010" "1010"                # 11-bit width and height
        f"{WIDTH - 1:011b}{CODED_HEIGHT - 1:011b}"
        "1" "111"                    # crop present, left/right/top zero
    )
    bits += _uvlc(CODED_HEIGHT - HEIGHT)
    bits += (
        "00"                 # default display delay, external timing
        "00000"              # §5.4.3 SB64, shared partition tree, no extensions
        "00"                 # §5.4.4 basic segment set, no sequence features
        "00000000"           # §5.4.5 disable optional intra tools including IBP
        "0000" "00"          # §5.4.6 translational motion, no masked compound/TMVP
        "0111" "01"          # 8-bit order hint, MV bank off, DRL reorder off
        "01" "0000" "000"    # implicit map, one explicit slot, no long-term IDs
        "00" "0" "0" "0"     # ns(5)=0, ns(3)=0, fixed DRL limits
        "00" "000000"        # no compound, TIP, MV trajectory, BAWP, CWP, IMB, DF
        "00" "0000000"       # no optical flow, refinement, BRU, MVD, GM, short masks
        "00"                 # §5.4.7 no screen content tools
        "0000" "1010"        # §5.4.8 chroma DCT only, reduced TX partitions
        "0000" "1" "10111" "0"  # TCQ, parity, avg CDF, separate UV off, Q deltas 0
        "00000" "01" "00"    # §5.4.10 filters off, DF parameter width 2
        "10" "100"           # §5.4.2 fixed uniform one-tile grid
        "0" "0" "1"          # no grain, no OBU extension data, trailing one
    )
    return _obu(1, _align(bits))


@lru_cache(maxsize=4*GOP_LIMIT)
def _frame(index: int, *, motion=False, adaptive=False, key_qindex=None) -> bytes:
    qindex = QINDEX if key_qindex is None else key_qindex
    if qindex not in (80, 104, 128):
        raise ValueError("Unsupported AV2 key quantizer")
    if motion and index:
        qindex = MOTION_INTER_QINDEX
    # §5.19 first tile group, §5.18.2 no multi-frame header, sequence id 0.
    bits = "111"
    if index:
        bits += "1"           # regular tile group, INTER_FRAME
    bits += f"10{index:08b}"  # immediate output, fixed size, order hint
    if index:
        bits += "11" "111" "0"  # primary none, no cross-frame CDFs, preserve key
    bits += "0"               # no intra block copy
    if index:
        bits += "00" "000"    # half-pel precision, fixed EIGHTTAP (zero MV used)
    bits += (
        f"{int(not adaptive)}"  # disable_cdf_update
        f"{qindex:08b}"
        "000"                 # no segmentation, matrices or delta Q
        "00"                  # no deblocking
        "0"                   # TX_MODE_LARGEST
    )
    if index:
        bits += "00"          # single prediction, no skip mode
    return _align(bits + "10")  # reduced_tx_set 2, §5.2.4 zero alignment


def packet(tile: bytes, index: int, *, ac=False, motion=False, adaptive=False, key_qindex=None) -> bytes:
    """Signal the FPGA's quantizer and within-tile CDF update policy."""
    if not isinstance(index, int) or not 0 <= index < GOP_LIMIT:
        raise ValueError("GOP position must be in 0..119")
    if not tile:
        raise ValueError("empty AV2 tile")
    seq = _sequence(ac=ac) if index == 0 else b""
    header = _frame(index, motion=motion, adaptive=adaptive, key_qindex=key_qindex)
    return _obu(2, b"") + seq + _obu(7 if index else 4, header + tile)
