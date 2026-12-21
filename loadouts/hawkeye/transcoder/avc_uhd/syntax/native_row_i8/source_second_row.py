"""Independent progressive I-slice CABAC parser with live regular and residual neighbors."""

from test_original_i16_ac import decode_ac
from test_original_i16_luma import BLOCK_COORDINATES, SCAN_TO_RASTER, raster
from test_original_i8_macroblock import decode_block
from test_sony_native_first_mb import require


def syntax(cabac, previous, left, top):
    decide = cabac.decision
    sparse = left or {"type": 0, "tx8": 0, "modes": [2] * 16, "chroma_mode": 0, "luma": 15, "chroma": 0}
    modes = [0] * 16
    tx = 0
    if decide(3 + (sparse["type"] != 0) + (top["type"] != 0)) == 0:
        kind = 0
        tx = decide(399 + sparse["tx8"] + top["tx8"])
        require(tx, "expected an actual second-row Intra8 transform")
        for x, y in ((0, 0), (2, 0), (0, 2), (2, 2)):
            if x:
                west_mode = modes[4*y+x-1]
            else:
                west_mode = sparse["modes"][4*y+3] if sparse["tx8"] else 2
            if y:
                above_mode = modes[4*(y-1)+x]
            else:
                above_mode = top["modes"][12+x] if top["tx8"] else 2
            predicted = 2 if x == 0 and left is None else min(west_mode, above_mode)
            if decide(68):
                selected = predicted
            else:
                remaining = sum(decide(69) << bit for bit in range(3))
                selected = remaining + (remaining >= predicted)
            for row in (y, y+1):
                modes[4*row+x:4*row+x+2] = [selected, selected]
    else:
        require(cabac.terminate() == 0, "unexpected source PCM macroblock")
        luma = 15 * decide(6)
        chroma = 1 + decide(8) if decide(7) else 0
        kind = 1 + 2 * decide(9) + decide(10) + 4 * chroma + 12 * int(luma != 0)
    chroma_mode = decide(64 + (sparse["chroma_mode"] != 0) + (top["chroma_mode"] != 0))
    if chroma_mode:
        chroma_mode += decide(67)
        if chroma_mode == 2:
            chroma_mode += decide(67)
    if kind == 0:
        luma = 0
        for idx in range(4):
            west_coded = (luma >> (idx - 1)) & 1 if idx & 1 else (sparse["luma"] >> (idx + 1)) & 1
            top_coded = (luma >> (idx - 2)) & 1 if idx & 2 else (top["luma"] >> (idx + 2)) & 1
            luma |= decide(73 + (not west_coded) + 2 * (not top_coded)) << idx
        left_chroma, top_chroma = sparse["chroma"], top["chroma"]
        chroma = decide(77 + (left_chroma > 0) + 2 * (top_chroma > 0))
        if chroma:
            chroma += decide(81 + (left_chroma == 2) + 2 * (top_chroma == 2))
    delta = 0
    if (kind or luma or chroma) and decide(60 + (previous["delta"] != 0)):
        unary = 1
        while decide(62 if unary == 1 else 63):
            unary += 1
            require(unary <= 52, "unexpected source bit pattern in QP delta")
        delta = (unary + 1) // 2 if unary & 1 else -(unary // 2)
    return {"type": kind, "tx8": tx, "modes": modes, "luma": luma, "chroma": chroma, "chroma_mode": chroma_mode,
            "delta": delta, "qp": (previous["qp"] + delta) % 52, "cabac": cabac.position()}


def residual(cabac, header, left, top, tables):
    decide, bypass = cabac.decision, cabac.bypass
    trace = cabac.trace
    blocks, coded = [], {}
    aside = left["coded"] if left else {}
    above = top["coded"]

    def small(cat, idx, ctx, parameters, scan, exists):
        if exists:
            flag, mask, _, _, end, levels = decode_ac(trace, decide, bypass, ctx, parameters)
        else:
            flag, mask, end, levels = 0, 0, cabac.position(), [0] * 16
        blocks.append((cat, idx, flag, mask, end, raster(levels[:len(scan)], scan), scan))
        return flag

    if header["tx8"]:
        for block in range(4):
            flag = (header["luma"] >> block) & 1
            significant, end, values = decode_block(trace, decide, bypass, flag, tables)
            blocks.append((5, block * 4, flag, significant, end, values, tables[-1]))
            x, y = 2 * (block % 2), 2 * (block // 2)
            coded.update({(0, x + col, y + row): flag for row in (0, 1) for col in (0, 1)})
    else:
        coded["y_dc"] = small(0, 48, 85 + aside.get("y_dc", 0 if left else 1) + 2 * above.get("y_dc", 0),
                               (105, 166, 227, 16), SCAN_TO_RASTER, True)
        for idx, (x,y) in enumerate(BLOCK_COORDINATES):
            west = coded[0, x-1, y] if x else aside.get((0, 3, y), 1)
            north = coded[0, x, y-1] if y else above[0, x, 3]
            coded[0, x, y] = small(1, idx, 89 + west + 2*north, (120, 181, 237, 15), SCAN_TO_RASTER[1:],
                                    (header["luma"] >> (idx // 4)) & 1)
    for plane in (1,2):
        coded[plane, "dc"] = small(3, 48+plane, 97 + aside.get((plane, "dc"), 1) + 2*above[plane, "dc"],
                                    (149, 210, 257, 4), range(4), header["chroma"] != 0)
    for plane in (1,2):
        for idx in range(4):
            x, y = idx % 2, idx // 2
            west = coded[plane, x-1, y] if x else aside.get((plane, 1, y), 1)
            north = coded[plane, x, y-1] if y else above[plane, x, 1]
            coded[plane, x, y] = small(4, 16*plane+idx, 101+west+2*north, (152, 213, 266, 15), SCAN_TO_RASTER[1:],
                                       header["chroma"] == 2)
    return blocks, coded
