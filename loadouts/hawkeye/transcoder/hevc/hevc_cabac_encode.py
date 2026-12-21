"""HEVC arithmetic-encoding model for the fixed intra coding-unit replay."""

from dataclasses import dataclass
import re

from replay_pcm import DONOR


# Part, MPM, chroma mode, chroma CBF, luma CBF, three skip contexts and P prediction mode.
INTRA_CONTEXT_INIT = (184, 184, 63, 94, 141)
PREDICTED_CONTEXT_INIT = (154, 184, 63, 94, 141, 197, 185, 201, 149)


def probability_tables():
    source = (DONOR / "rtl/hevc/hevc_cabac_tables.svh").read_text()
    ranges = tuple(bytes.fromhex(row) for row in re.findall(r"32'h([a-fA-F0-9]{8})", source))
    next_lps = tuple(map(int, re.findall(r"6'd(\d+)", source)))
    if len(ranges) != 64 or len(next_lps) != 64:
        raise ValueError("Expected the HEVC probability tables from the donor decoder")
    return ranges, next_lps


RANGES, NEXT_LPS = probability_tables()


@dataclass
class Context:
    state: int
    mps: int

    @classmethod
    def initial(cls, value, qp=24):
        slope = (value >> 4) * 5 - 45
        intercept = (value & 15) * 8 - 16
        probability = min(126, max(1, ((slope * qp) >> 4) + intercept))
        return cls(probability - 64, 1) if probability >= 64 else cls(63 - probability, 0)


class Cabac:
    def __init__(self, *, predicted=False):
        initial = PREDICTED_CONTEXT_INIT if predicted else INTRA_CONTEXT_INIT
        self.context = tuple(Context.initial(value) for value in initial)
        self.bytes = bytearray()
        self.restart()

    def restart(self):
        self.range = 510
        self.low = 0
        self.bits_left = 23
        self.buffered = 255
        self.pending = 0

    def _write_out(self):
        if self.bits_left >= 12:
            return
        lead = self.low >> (24 - self.bits_left)
        self.bits_left += 8
        self.low &= (1 << (32 - self.bits_left)) - 1
        if lead == 255:
            self.pending += 1
            return
        if self.pending:
            carry = lead >> 8
            self.bytes.append(self.buffered + carry)
            self.bytes.extend(bytes([(255 + carry) & 255]) * (self.pending - 1))
        self.buffered = lead & 255
        self.pending = 1

    def _renorm(self):
        shift = 9 - self.range.bit_length()
        self.range <<= shift
        self.low <<= shift
        self.bits_left -= shift
        self._write_out()

    def regular(self, context, value):
        model = self.context[context]
        least = RANGES[model.state][(self.range >> 6) & 3]
        self.range -= least
        if value != model.mps:
            self.low += self.range
            self.range = least
            if not model.state:
                model.mps ^= 1
            model.state = NEXT_LPS[model.state]
        elif model.state < 62:
            model.state += 1
        self._renorm()

    def bypass(self, value):
        self.low = (self.low << 1) + value * self.range
        self.bits_left -= 1
        self._write_out()

    def terminate(self, value):
        self.range -= 2
        if value:
            self.low += self.range
            self.range = 2
        self._renorm()

    def finish(self, *, trailing):
        boundary = 1 << (32 - self.bits_left)
        if self.low & boundary:
            self.bytes.append((self.buffered + 1) & 255)
            self.bytes.extend(bytes(max(0, self.pending - 1)))
            self.low -= boundary
        elif self.pending:
            self.bytes.append(self.buffered)
            self.bytes.extend(b"\xff" * (self.pending - 1))
        remaining = 24 - self.bits_left
        payload = self.low >> 8
        if trailing:
            payload = (payload << 1) | 1
            remaining += 1
        padding = -remaining % 8
        self.bytes.extend((payload << padding).to_bytes((remaining + padding) // 8, "big"))
