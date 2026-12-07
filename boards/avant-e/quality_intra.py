# SPDX-License-Identifier: 0BSD
"""1080p AV1 intra model ported from the SCU200 luma AC bench.

This experimental all-key stream uses 32x32 luma and 16x16 chroma DCT blocks.
A joined Avant simulation can supply the luma AC projection instead of the C shim.
"""

from argparse import ArgumentParser
from collections import Counter
from contextlib import ExitStack
from ctypes import CDLL, POINTER, byref, c_int, c_int32, c_uint8, cast
from dataclasses import dataclass
from functools import cache
import json
from math import cos, pi, sqrt
from pathlib import Path
from struct import unpack
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scu200/source/tests"))

from grid_model import leb128
from model import bit, cdf, range_bytes
from quality_intra_tables import load_tables
from spatial_model import INTRA, ROOT_CDF_BOUNDS, block_order, symbols
from spatial_hd_model import FRAME_BYTES, HEIGHT, WIDTH, from_yuv, means_of

SEQUENCE_PREFIX = bytes.fromhex("12000a0b0000004eabbfc371d6002032")
FRAME_HEADER = int.from_bytes(bytes.fromhex("188d00000080"), "big")


@dataclass(frozen=True)
class CoefficientSyntax:
    size: int
    scan: list
    skip_cdfs: list
    eob_cdf: list
    eob_extra_cdfs: list
    base_cdfs: list
    base_eob_cdfs: list
    br_cdfs: list
    dc_sign_cdfs: list
    offsets: list


def configure(qindex, spec_html, transform, keep):
    global lib, luma_syntax, chroma_syntax, significance_neighbors, magnitude_neighbors
    global dc_step, ac_step
    lib = CDLL(str(transform.resolve()))
    lib.init_av1.restype = None
    lib.init_av1()
    lib.quant_step.argtypes = (c_int, c_int)
    projectors = [lib.project_luma, lib.project_chroma]
    if keep == 16:
        projectors.append(lib.project_luma16)
    for function in projectors:
        function.argtypes = (POINTER(c_uint8), c_int, c_int, POINTER(c_int32), POINTER(c_int32))
        function.restype = None
    for name in ("reconstruct_luma", "reconstruct_chroma"):
        function = getattr(lib, name)
        function.argtypes = (POINTER(c_int32), c_int, POINTER(c_uint8))
        function.restype = None

    tables = load_tables(spec_html)
    significance_neighbors = tables["Sig_Ref_Diff_Offset"][0]
    magnitude_neighbors = tables["Mag_Ref_Offset_With_Tx_Class"][0]
    q_context = sum(qindex > cutoff for cutoff in (20, 60, 120))

    def syntax(size, context, chroma):
        eob = tables[f"Default_Eob_Pt_{size * size}_Cdf"][q_context][chroma]
        return CoefficientSyntax(
            size, tables[f"Default_Scan_{size}x{size}"],
            tables["Default_Txb_Skip_Cdf"][q_context][context],
            eob[0] if chroma else eob,
            tables["Default_Eob_Extra_Cdf"][q_context][context][chroma],
            tables["Default_Coeff_Base_Cdf"][q_context][context][chroma],
            tables["Default_Coeff_Base_Eob_Cdf"][q_context][context][chroma],
            tables["Default_Coeff_Br_Cdf"][q_context][context][chroma],
            tables["Default_Dc_Sign_Cdf"][q_context][chroma],
            tables["Coeff_Base_Ctx_Offset"][context],
        )

    luma_syntax = syntax(32, 3, 0)
    chroma_syntax = syntax(16, 2, 1)
    dc_step = lib.quant_step(qindex, 1)
    ac_step = lib.quant_step(qindex, 0)


def dct_basis(size, keep=8):
    return (c_int32 * (keep * size))(*(
        round(4096 * sqrt((1 if frequency == 0 else 2) / size) *
              cos(pi * frequency * (sample + 0.5) / size))
        for frequency in range(keep) for sample in range(size)
    ))


luma_basis = dct_basis(32)
luma_basis16 = dct_basis(32, 16)
chroma_basis = dct_basis(16)


@cache
def inverse_cdf(values, value):
    return cdf(tuple(32768 - probability for probability in values[:-1]), value)


def neighbor_magnitude(levels, size, row, column, offsets, cap):
    return sum(min(abs(levels.get((row + dy) * size + column + dx, 0)), cap)
               for dy, dx in offsets if row + dy < size and column + dx < size)


def coefficient_symbols(levels, syntax, skip_context, adjacent):
    scan, size = syntax.scan, syntax.size
    yield inverse_cdf(tuple(syntax.skip_cdfs[skip_context]), not levels)
    if not levels:
        return
    eob = 1 + max(scan.index(position) for position in levels)
    point = (eob - 1).bit_length() + 1
    yield inverse_cdf(tuple(syntax.eob_cdf), point - 1)
    if point >= 3:
        extra = eob - 1 - (1 << (point - 2))
        bits = point - 2
        yield inverse_cdf(tuple(syntax.eob_extra_cdfs[point - 3]), extra >> (bits - 1))
        yield from (bit((extra >> shift) & 1) for shift in range(bits - 2, -1, -1))
    for index in range(eob - 1, -1, -1):
        position = scan[index]
        row, column = divmod(position, size)
        magnitude = abs(levels.get(position, 0))
        if index == eob - 1:
            ctx = (index > 0) + (index > size * size // 8) + (index > size * size // 4)
            yield inverse_cdf(tuple(syntax.base_eob_cdfs[ctx]), min(3, magnitude) - 1)
        else:
            nearby = neighbor_magnitude(levels, size, row, column, significance_neighbors, 3)
            ctx = 0 if position == 0 else min((nearby + 1) >> 1, 4) + syntax.offsets[min(row, 4)][min(column, 4)]
            yield inverse_cdf(tuple(syntax.base_cdfs[ctx]), min(3, magnitude))
        if magnitude > 2:
            nearby = neighbor_magnitude(levels, size, row, column, magnitude_neighbors, 15)
            ctx = min((nearby + 1) >> 1, 6) + (0 if position == 0 else 7 if row < 2 and column < 2 else 14)
            for base in range(3, 13, 3):
                value = min(3, magnitude - base)
                yield inverse_cdf(tuple(syntax.br_cdfs[ctx]), value)
                if value < 3:
                    break
    for position in scan[:eob]:
        level = levels.get(position, 0)
        if not level:
            continue
        if position == 0:
            sign = sum(((value > 0) - (value < 0)) * span for value, span in adjacent)
            context = 1 if sign < 0 else 2 if sign > 0 else 0
            yield inverse_cdf(tuple(syntax.dc_sign_cdfs[context]), level < 0)
        else:
            yield bit(level < 0)
        if abs(level) > 14:
            tail = f"{abs(level) - 14:b}"
            yield from (bit(0) for _ in tail[1:])
            yield from (bit(int(value)) for value in tail)


def chroma_sample(level, prediction):
    row = (level * dc_step * 2896 + 2048) >> 12
    col = (((row + 2) >> 2) * 2896 + 2048) >> 12
    return min(255, max(0, prediction + ((col + 8) >> 4)))


def level_for(coefficient, step, scale=8):
    magnitude = (abs(coefficient) * scale + step//2) // step
    return -magnitude if coefficient < 0 else magnitude


def tile_order(columns, rows, tiles):
    tile_width = columns // tiles
    for tile in range(tiles):
        for x, y in block_order(tile_width, rows):
            yield tile, x, x + tile * tile_width, y


def frame_data(qindex, commands):
    q_header = (FRAME_HEADER & ~(255 << 29)) | qindex << 29
    if len(commands) == 1:
        return q_header.to_bytes(6, "big") + range_bytes(commands[0])
    first, second = map(range_bytes, commands)
    if len(first) > 65536:
        raise ValueError("First tile exceeds the declared two-byte size field")
    prefix = q_header >> 39
    suffix = (q_header >> 4) & ((1 << 33) - 1)
    two_tile_header = (((prefix << 6) | 0b100001) << 33) | suffix
    # All tiles are in this OBU. The tile group start/end flag is zero.
    return two_tile_header.to_bytes(6, "big") + b"\0" + (len(first) - 1).to_bytes(2, "little") + first + second


def block_prediction(plane, width, height, x, y, size, has_left):
    edge = []
    if y:
        edge.extend(plane[(y - 1) * width + x:(y - 1) * width + x + size])
    if has_left:
        edge.extend(plane[min(y + row, height - 1) * width + x - 1] for row in range(size))
    return (sum(edge) + len(edge) // 2) // len(edge) if edge else 128


def project_block(project, source, offset, stride, extent, basis, frequencies=8):
    transform = (c_int32 * (frequencies * frequencies))()
    start = cast(byref(source, offset), POINTER(c_uint8))
    project(start, stride, extent, basis, transform)
    return transform


def ac_levels(transform, size, keep, ac_scale, frequencies=8):
    levels = {}
    for row in range(keep):
        for col in range(keep):
            if row or col:
                level = level_for(transform[row * frequencies + col], ac_step * ac_scale) * ac_scale
                if level:
                    levels[row * size + col] = level
    return levels


def reconstruct(function, plane, x, y, width, size, extent, levels, prediction, shift):
    coeff, pixels = (c_int32 * (size * size))(), (c_uint8 * (size * size))()
    for pos, value in levels.items():
        dequant = (abs(value) * (dc_step if not pos else ac_step)) >> shift
        # The scalar libaom inverse transform stores coefficients transposed.
        address = (pos % size) * size + pos // size
        coeff[address] = -dequant if value < 0 else dequant
    function(coeff, prediction, pixels)
    for row in range(extent):
        pos = (y + row) * width + x
        plane[pos:pos + size] = bytes(pixels[row * size:(row + 1) * size])


def picture(source, keep, chroma_keep, ac_scale, qindex, tiles, rtl_luma=None, trace=None):
    columns = WIDTH // 32
    rows = (HEIGHT + 31) // 32
    count = columns * rows
    means = means_of(source)
    original_luma = None
    if rtl_luma is None and keep > 1:
        original_luma = (c_uint8 * (WIDTH * HEIGHT)).from_buffer_copy(source[:WIDTH * HEIGHT])
    luma = bytearray(WIDTH * HEIGHT)
    dc = [0] * count
    chroma_dc = [[0, 0] for _ in range(count)]
    chroma = [[128, 128] for _ in range(count)]
    chroma_nonzero = [[False, False] for _ in range(count)]
    uv_width, uv_height = WIDTH // 2, HEIGHT // 2
    chroma_planes = [bytearray(uv_width * uv_height) for _ in range(2)]
    original_chroma = [(c_uint8 * (uv_width * uv_height)).from_buffer_copy(source[WIDTH * HEIGHT + p::2])
                       for p in range(2)] if chroma_keep > 1 else []
    stats = Counter()
    orders = {y * 32 + x: luma_syntax.scan.index(y * 32 + x)
              for y in range(keep) for x in range(keep)}
    all_commands = [[] for _ in range(tiles)]
    for tile, local_x, tile_x, tile_y in tile_order(columns, rows, tiles):
        commands = all_commands[tile]
        x, y = tile_x * 32, tile_y * 32
        extent = min(32, HEIGHT - y)
        i = tile_y * columns + tile_x
        if not tile_x % 2 and not tile_y % 2:
            commands.append(ROOT_CDF_BOUNDS[(tile_y > 0) + 2 * (local_x > 0)])
        commands.extend(INTRA)
        left, above = (i - 1 if local_x else None), (i - columns if y else None)
        neighbors = [index for index in (left, above) if index is not None]
        prediction = block_prediction(luma, WIDTH, HEIGHT, x, y, 32, local_x)
        level = level_for(means[i][0] - prediction, dc_step, 256)
        dc[i] = level
        levels = {0: level} if level else {}
        if keep > 1:
            frequencies = 16 if keep == 16 else 8
            if rtl_luma is None:
                project, basis = (lib.project_luma16, luma_basis16) if keep == 16 else (lib.project_luma, luma_basis)
                transform = project_block(project, original_luma, y * WIDTH + x,
                                          WIDTH, extent, basis, frequencies)
            else:
                transform = rtl_luma[i * 64:(i + 1) * 64]
            levels.update(ac_levels(transform, 32, keep, ac_scale, frequencies))
        adjacent = [(dc[j], extent if j == left else 32) for j in neighbors]
        luma_commands = list(coefficient_symbols(levels, luma_syntax, 0, adjacent))
        if keep == 1 and qindex == 104:
            assert luma_commands == list(symbols(level, adjacent, False))
        commands.extend(luma_commands)
        stats["luma_symbols"] += len(luma_commands)
        stats["positions_visited"] += max((orders[p] + 1 for p in levels), default=0)
        stats["ac_nonzero"] += len(levels) - bool(level)
        reconstruct(lib.reconstruct_luma, luma, x, y, WIDTH, 32, extent, levels, prediction, 1)
        for p in range(2):
            if chroma_keep == 1:
                predictions = [chroma[j][p] for j in neighbors]
                prediction = (sum(predictions) + len(predictions) // 2) // len(predictions) if predictions else 128
            else:
                prediction = block_prediction(chroma_planes[p], uv_width, uv_height, x // 2, y // 2,
                                              16, local_x)
            delta = means[i][p + 1] - prediction
            level = level_for(delta, dc_step, 128)
            if delta and keep == chroma_keep == 1 and qindex == 104:
                level = max(3, level) if delta > 0 else min(-3, level)
            levels = {0: level} if level else {}
            if chroma_keep > 1:
                transform = project_block(lib.project_chroma, original_chroma[p],
                                          y // 2 * uv_width + x // 2, uv_width, extent // 2,
                                          chroma_basis)
                levels.update(ac_levels(transform, 16, chroma_keep, ac_scale))
            adjacent = [(chroma_dc[j][p], extent if j == left else 32) for j in neighbors]
            skip = 7 + sum(chroma_nonzero[j][p] for j in neighbors)
            commands.extend(coefficient_symbols(levels, chroma_syntax, skip, adjacent))
            chroma_dc[i][p] = level
            chroma_nonzero[i][p] = bool(levels)
            stats["chroma_ac_nonzero"] += len(levels) - bool(level)
            if chroma_keep == 1:
                chroma[i][p] = chroma_sample(level, prediction)
            else:
                reconstruct(lib.reconstruct_chroma, chroma_planes[p], x // 2, y // 2, uv_width,
                            16, extent // 2, levels, prediction, 0)
    planar = bytearray(luma)
    if chroma_keep == 1:
        for p in range(2):
            for y in range(rows):
                line = b"".join(bytes([chroma[y * columns + x][p]]) * 16 for x in range(columns))
                planar.extend(line * min(16, uv_height - y * 16))
    else:
        for plane in chroma_planes:
            planar.extend(plane)
    if trace is not None:
        for tile, commands in enumerate(all_commands):
            with (trace / f"commands-{tile}.hex").open("w") as output:
                for fl, fh, symbol, maximum in commands:
                    output.write(f"{(fl<<24)|(fh<<8)|(symbol<<4)|maximum:010x}\n")
            tile_bytes = range_bytes(commands)
            (trace / f"bytes-{tile}.hex").write_text("".join(f"{byte:02x}\n" for byte in tile_bytes))
    coded = frame_data(qindex, all_commands)
    stats["symbols"] = sum(map(len, all_commands))
    stats["tile_peak_symbols"] = max(map(len, all_commands))
    if tiles == 2:
        tile_first = int.from_bytes(coded[7:9], "little")+1
        stats["tile_max_bytes"] = max(tile_first, len(coded)-9-tile_first)
    else:
        stats["tile_max_bytes"] = len(coded)-6
    return SEQUENCE_PREFIX + leb128(len(coded)) + coded, planar, stats


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="1920x1080 planar yuv420p frames")
    parser.add_argument("output", type=Path)
    parser.add_argument("--spec-html", type=Path, required=True,
                        help="AV1 Bitstream and Decoding Process Specification HTML")
    parser.add_argument("--transform", type=Path, required=True,
                        help="shared library built from quality_intra_transform.c")
    parser.add_argument("--luma-coefficients", type=Path,
                        help="RTL int16le projections in raster 32x32 blocks with 8x8 coefficients each")
    parser.add_argument("--keep", type=int, choices=(1, 2, 4, 8, 16), default=8,
                        help="luma frequencies retained per axis (16 uses software projection)")
    parser.add_argument("--chroma-keep", type=int, choices=(1, 2, 4, 8), default=1)
    parser.add_argument("--max-pictures", type=int, default=1)
    parser.add_argument("--ac-scale", type=int, default=1)
    parser.add_argument("--qindex", type=int, default=160)
    parser.add_argument("--tiles", type=int, choices=(1, 2), default=2)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.qindex <= 255:
        parser.error("qindex must be 1 through 255")
    if args.max_pictures < 1 or args.ac_scale < 1:
        parser.error("max-pictures and ac-scale must be positive")
    if args.luma_coefficients and args.keep > 8:
        parser.error("RTL coefficient dumps supply at most 8x8 luma coefficients")
    configure(args.qindex, args.spec_html, args.transform, args.keep)
    args.output.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        stream = stack.enter_context(args.source.open("rb"))
        av1 = stack.enter_context((args.output / "model.obu").open("wb"))
        yuv = stack.enter_context((args.output / "model.yuv").open("wb"))
        coefficient_stream = None
        if args.luma_coefficients:
            coefficient_stream = stack.enter_context(args.luma_coefficients.open("rb"))
        coefficient_count = (WIDTH // 32) * ((HEIGHT + 31) // 32) * 64
        for index in range(args.max_pictures):
            raw = stream.read(FRAME_BYTES)
            if len(raw) != FRAME_BYTES:
                raise ValueError(f"Missing complete YUV frame {index}")
            rtl_luma = None
            if coefficient_stream:
                data = coefficient_stream.read(coefficient_count * 2)
                if len(data) != coefficient_count * 2:
                    raise ValueError(f"Missing complete luma coefficient frame {index}")
                rtl_luma = unpack(f"<{coefficient_count}h", data)
            trace = args.output if args.trace and index == 0 else None
            packet, reconstruction, stats = picture(from_yuv(raw), args.keep, args.chroma_keep,
                                                     args.ac_scale, args.qindex, args.tiles, rtl_luma, trace)
            av1.write(packet)
            yuv.write(reconstruction)
            print(json.dumps({"index": index, "bytes": len(packet), **stats}), flush=True)


if __name__ == "__main__":
    main()
