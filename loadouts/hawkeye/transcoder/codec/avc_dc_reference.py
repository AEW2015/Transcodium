#!/usr/bin/env python3
"""Independent I16x16 DC/PCM bitstream and reconstruction oracle."""

from pathlib import Path

import numpy as np

from generate_avc_headers import prefix, signed, unsigned


WIDTH, HEIGHT = 1920, 1080
FRAME_BYTES = WIDTH * HEIGHT * 3 // 2
MACROBLOCK_COLS, MACROBLOCK_ROWS = 120, 68
MAX_ERROR = 16


class Bits:
    def __init__(self, partial):
        self.data = bytearray()
        self.partial = partial

    def append(self, bits):
        self.partial += bits
        while len(self.partial) >= 8:
            self.data.append(int(self.partial[:8], 2))
            self.partial = self.partial[8:]

    def align(self):
        self.append("0" * (-len(self.partial) % 8))


def phase_prediction(frame, x, y, size, available):
    top_present, left_present = available
    top = list(map(int, frame[y - 1, x:x + size])) if top_present else []
    left = list(map(int, frame[y:y + size, x - 1])) if left_present else []
    if size == 16:
        count = len(top) + len(left)
        mean = (sum(top) + sum(left) + count // 2) // count if count else 128
        return np.full((16, 16), mean, dtype=np.uint8)
    tile = np.empty((8, 8), dtype=np.uint8)
    for row in range(2):
        for column in range(2):
            use_top = top_present and (not left_present or row == column or row == 0)
            use_left = left_present and (not top_present or row == column or column == 0)
            edge = (top[4 * column:4 * column + 4] if use_top else []) + (left[4 * row:4 * row + 4] if use_left else [])
            start_y, start_x = 4 * row, 4 * column
            tile[start_y:start_y + 4, start_x:start_x + 4] = (sum(edge) + len(edge) // 2) // len(edge) if edge else 128
    return tile


def escape(data, zeros):
    for byte in data:
        if zeros == 2 and byte < 4:
            yield 3
            zeros = 0
        yield byte
        zeros = zeros + 1 if byte == 0 else 0


def run_frame(picture, sequence, max_error=MAX_ERROR):
    luma = WIDTH * HEIGHT
    planes = (np.frombuffer(picture, dtype=np.uint8, count=luma).reshape(HEIGHT, WIDTH),
              np.frombuffer(picture, dtype=np.uint8, count=luma // 4, offset=luma).reshape(HEIGHT // 2, WIDTH // 2),
              np.frombuffer(picture, dtype=np.uint8, count=luma // 4, offset=luma + luma // 4).reshape(HEIGHT // 2, WIDTH // 2))
    padded = [np.pad(plane, ((0, 8 if index == 0 else 4), (0, 0)), mode="edge") for index, plane in enumerate(planes)]
    recon = [np.empty_like(plane) for plane in padded]
    previous_pcm = np.zeros((MACROBLOCK_ROWS, MACROBLOCK_COLS), dtype=bool)
    stream_header, partial = prefix(sequence % 2, pcm_first=False)
    bits = Bits(partial)
    pcm_count, dc_after_pcm = 0, 0
    for row in range(MACROBLOCK_ROWS):
        for column in range(MACROBLOCK_COLS):
            features = []
            available = (row > 0, column > 0)
            for plane, reference, size in zip(padded, recon, (16, 8, 8), strict=True):
                y, x = row * size, column * size
                region = (slice(y, y + size), slice(x, x + size))
                predicted = phase_prediction(reference, x, y, size, available)
                features.append((plane[region], reference[region], predicted))
            pcm = any(np.max(np.abs(raw.astype(np.int16) - prediction)) > max_error for raw, _, prediction in features)
            previous_pcm[row, column] = pcm
            if pcm:
                pcm_count += 1
                bits.append(unsigned(25))
                bits.align()
                for raw, block, _ in features:
                    block[:] = raw
                    bits.data.extend(raw.tobytes())
            else:
                n_high = (row and previous_pcm[row - 1, column]) or (column and previous_pcm[row, column - 1])
                dc_after_pcm += bool(n_high)
                bits.append(unsigned(3) + unsigned(0) + signed(0) + ("000011" if n_high else "1"))
                for _, block, prediction in features:
                    block[:] = prediction
    bits.append("1")
    bits.align()
    initial_zeros = len(stream_header) - len(stream_header.rstrip(b"\0"))
    access_unit = stream_header + bytes(escape(bits.data, initial_zeros))
    visible = b"".join(plane[:shape.shape[0]].tobytes() for plane, shape in zip(recon, planes, strict=True))
    return access_unit, visible, pcm_count, dc_after_pcm


def generate(input_path, out, *, max_error=MAX_ERROR):
    rows = []
    with Path(input_path).open("rb") as source, (out / "oracle.h264").open("wb") as bits, \
            (out / "oracle.i420").open("wb") as planar:
        while picture := source.read(FRAME_BYTES):
            if len(picture) != FRAME_BYTES:
                raise ValueError("Partial visible 1080p I420 frame")
            encoded, reconstruct, pcm, mixed = run_frame(picture, len(rows), max_error)
            bits.write(encoded)
            planar.write(reconstruct)
            rows.append({"bytes": len(encoded), "pcm_macroblocks": pcm,
                         "zero_residual_macroblocks": MACROBLOCK_ROWS * MACROBLOCK_COLS - pcm,
                         "zero_residual_after_pcm": mixed})
    return rows
