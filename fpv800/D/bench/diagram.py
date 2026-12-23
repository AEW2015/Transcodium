"""Render the signed D design and its LPC7 transport schedule alongside C's figures."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / 'C/bench'))
from plot import header, export, FG, TEAL, ORANGE, BLUE, NOTE, GRID, BOX, INNER
from art import ASSETS

W, H = 1800, 1180
VIOLET = '#d1bbff'
MINT_BG, BLUE_BG, GOLD_BG = '#124443', '#203e5c', '#473623'


def architecture():
    impl = json.loads((ROOT / 'implementation.json').read_text())
    released = impl['release']
    route = next(r for r in impl['routes'] if r['seed'] == released['seed'])
    assert route['status'] == 'PASS_IN_SCOPE'
    assert route['hashes']['routed.bit'] == released['image_sha256']
    slack = {k: v['worst']['slack_ns'] for k, v in route['corners'].items()}
    setup = min(slack['setup_hot'], slack['setup_cold'])
    hold = slack['hold_cold']
    use = impl['map']['resources']
    last = impl['hierarchy']['last_ram_cells']
    p = {v['height']: v for v in impl['profiles'] if v['fps'] == 30}
    pad = p[480]['pad_words_per_block'] * 4
    prefix = p[480]['output_zero_prefix_bytes']
    h2c = p[480]['blocks'] * (384 + pad) + p[480]['input_tail_bytes']
    assert (pad, prefix, h2c) == (256, 491520, 3133440)
    assert p[360]['blocks'] * (384 + pad) + p[360]['input_tail_bytes'] == h2c
    assert p[360]['output_zero_prefix_bytes'] == prefix
    assert p[480]['bytes_each_direction'] == p[480]['blocks'] * 17 * 16

    title = 'Overlapping PCIe transfers with an on-chip reference'
    subtitle = ('D   /   Native 640 × 360 or 854 × 480 I420 input   ·   Q160   ·   '
                'One DMA request per picture   ·   No FPGA scaling')
    a = header(W, H, title, subtitle)
    defs = (ASSETS / 'icons.svg').read_text()
    a.add(defs[defs.index('<defs>'):defs.index('</defs>') + 7])

    def icon(name, x, y, size=31):
        span = {'host': 16, 'pcie': 38, 'chip': 20, 'tile': 13, 'memory': 35}[name]
        a.add(f'<use xlink:href="#icon-{name}" transform="translate({x} {y}) scale({size/span})"/>')

    def arrow(path, x, y, angle=0, c=NOTE):
        a.path(path, stroke=c, w=3.5)
        a.add(f'<path transform="translate({x} {y}) rotate({angle})" d="M-13 -8 L0 0 L-13 8" '
              f'fill="none" stroke="{c}" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>')

    def module(x, w, symbol, name, l1, l2, color, fill):
        a.rect(x, 268, w, 133, fill, 16)
        icon(symbol, x + 35, 301)
        a.txt(x + 62, 310, name, 26, color, fit=w-78)
        a.txt(x + 20, 348, l1, 22, FG, bold=False, fit=w-40)
        a.txt(x + 20, 380, l2, 22, NOTE, bold=False, fit=w-40)

    # Functional data flow. Modules are equal-height labels, not area encodings.
    a.rect(321, 201, 1158, 390, BOX, 24)
    a.mono(348, 244, 'CERTUSPRO-NX   /   FPGA', 23, TEAL)
    a.mono(1452, 244, 'DMA   250 MHz     •     CODEC   83.33 MHz', 21, NOTE, 'end')
    module(54, 219, 'host', 'Host input', 'Pack native I420', 'Morton block order', BLUE, INNER)
    module(348, 302, 'pcie', 'PCIe ingress', 'Check and strip padding', 'Buffer up to 16 blocks', TEAL, MINT_BG)
    module(701, 398, 'chip', 'AV1 encoder', 'Collocated 16 × 16 prediction', 'Transform and reconstruct', ORANGE, GOLD_BG)
    module(1150, 302, 'tile', 'PCIe return', 'Send zero prefix early', 'Hold tile and metadata', BLUE, BLUE_BG)
    module(1527, 219, 'host', 'Host output', 'Verify envelope', 'Wrap AV1 OBUs', BLUE, INNER)
    for x, z in [(273,348), (650,701), (1099,1150), (1452,1527)]:
        arrow(f'M{x} 334 H{z-6}', z-6, 334)
    for x, label, count in [(54, 'HOST → FPGA', h2c), (1527, 'FPGA → HOST', 524288)]:
        a.mono(x, 475, label, 21, BLUE)
        a.txt(x, 514, f'{count:,} B', 26, FG)
        a.txt(x, 547, 'per picture', 22, NOTE, bold=False)

    a.rect(348, 477, 1104, 90, '#302e4e', 14)
    icon('memory', 398, 522, 55)
    a.txt(448, 516, 'On-chip LAST', 25, VIOLET)
    a.txt(448, 547, '17 × 128 bits per block', 21, FG, bold=False)
    a.txt(756, 516, f"Even blocks use {last['LRAM']} LRAMs", 21, FG, bold=False)
    a.txt(756, 547, f"Odd blocks use {last['EBR']} EBRs", 21, FG, bold=False)
    a.mono(1426, 516, '480p   /   ONE FRAME', 20, VIOLET, 'end')
    a.txt(1426, 547, f"{p[480]['bytes_each_direction']:,} bytes", 23, FG, 'end')
    arrow('M780 477 V407', 780, 407, -90, TEAL)
    arrow('M1020 401 V471', 1020, 471, 90, ORANGE)
    a.mono(759, 445, 'Read previous block', 20, TEAL, 'end')
    a.mono(1041, 445, 'Replace after use', 20, ORANGE)

    # Equal 128-byte cells indicate bytes in an input record. Timeline widths are schematic.
    a.rect(54, 619, 616, 293, BOX, 20)
    a.txt(80, 666, 'Input schedule', 28, FG)
    a.mono(644, 665, f'{384+pad} B / BLOCK', 20, TEAL, 'end')
    a.txt(80, 706, 'Each cell carries 128 bytes.', 22, NOTE, bold=False)
    for j, word in enumerate(['Y', 'Y', 'U + V', '0x80', '0x80']):
        x = 80 + j*114
        a.rect(x, 730, 108, 56, MINT_BG if j < 3 else BLUE_BG, 8)
        a.mono(x+54, 766, word, 23, TEAL if j < 3 else BLUE, 'middle')
    a.txt(248, 822, '384 B of samples', 21, TEAL, 'middle')
    a.txt(533, 822, f'{pad} B of padding', 21, BLUE, 'middle')
    a.txt(80, 878, 'Only the samples enter the pixel buffer.', 22, FG, bold=False)

    a.rect(692, 619, 1054, 293, BOX, 20)
    a.txt(718, 666, 'When the FPGA can return data', 28, FG)
    a.mono(1719, 665, 'SCHEMATIC   /   TIME →', 20, NOTE, 'end')
    for label, y in [('Input', 727), ('Return', 795)]:
        a.txt(718, y, label, 22, FG)
    for x, y, w, text, color, fill in [
            (820, 692, 157, 'First block', TEAL, MINT_BG),
            (983, 692, 302, 'Remaining blocks', TEAL, MINT_BG),
            (1291, 692, 172, 'Tail padding', BLUE, BLUE_BG),
            (983, 760, 380, f'{prefix//1024} KiB of zeros', BLUE, BLUE_BG),
            (1500, 760, 219, 'Tile + metadata', ORANGE, GOLD_BG)]:
        a.rect(x, y, w, 52, fill, 8)
        a.txt(x+w/2, y+34, text, 21, color, 'middle', fit=w-15)
    a.add(f'<path d="M980 686 V819 M1497 686 V819" stroke="{NOTE}" stroke-width="2" stroke-dasharray="5 5"/>')
    a.txt(718, 852, 'The zero prefix can start once the first block passes validation.', 22, FG, bold=False)
    a.txt(718, 883, 'The tile waits for the full input, encoding, LAST writes and prefix to finish.', 22, NOTE, bold=False, fit=999)

    a.txt(54, 962, 'Mapped resources', 28, FG)
    a.txt(1745, 962, f"Routed seed {route['seed']}   ·   Worst setup slack {setup:+.3f} ns   ·   Hold slack {hold:+.3f} ns",
          23, NOTE, 'end', bold=False)
    for j, (idx, label) in enumerate([('LUT4s', 'LUT4'), ('SLICE registers', 'Registers'),
                                       ('Block RAMs', 'EBR'), ('Large RAMs', 'LRAM'),
                                       ('Multipliers (18x18)', 'MULT9')]):
        x, scale = 54 + j * 343, 2 if j == 4 else 1
        n, cap = [int(use[idx][k]*scale) for k in ('used', 'capacity')]
        a.txt(x, 1010, label, 22, FG)
        a.mono(x+308, 1010, f'{100*n/cap:.1f}%', 21, TEAL, 'end')
        a.rect(x, 1030, 308, 13, GRID, 6)
        a.rect(x, 1030, 308*n/cap, 13, TEAL, 6)
        a.mono(x, 1078, f'{n:,} / {cap:,}', 22, NOTE)
    a.line(54, 1107, 1745, 1107, GRID)
    a.txt(54, 1150, 'C and D move the same number of bytes. D overlaps return padding with input and encoding. The host strips the zero prefix before AV1 delivery.',
          22, NOTE, bold=False, fit=1690)
    export(a, 'transport-map', W, H, title)


if __name__ == '__main__':
    architecture()
