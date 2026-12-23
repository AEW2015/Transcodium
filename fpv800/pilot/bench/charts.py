"""Static FPGA and matched replay figures. Run after results.py and receiver_report.py.

Use system python3 -B pilot/bench/charts.py. Input consists only of the two
verified report sets and their per-clip numeric traces. No video is needed.
"""
from bisect import bisect_right
import csv
from hashlib import sha256
from html import escape
import json
import math
from pathlib import Path
from statistics import mean
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from C.bench.plot import (Art, render, point, polygon, BG, FG, TEAL, ORANGE,
                          BLUE, PINK, NOTE, GRID, BOX, INNER)

D = ROOT/'pilot/results'
ARCH = {'F': 'On-chip memory', 'H': 'External LPDDR4'}
LABEL = ('Previous sender + fixed filter', 'Revised sender + fixed filter',
         'Revised sender + adaptive filter')
SHORT = ('Previous · fixed', 'Revised · fixed', 'Revised · adaptive')
CASES = (('control', 'current'), ('final', 'current'), ('final', 'filter'))
COLORS = (BLUE, ORANGE, TEAL)
LILAC = '#c8baff'
INK = '#081725'
CHIPS = ('F', 'H')
IDS = tuple(f'{i:02d}' for i in range(1, 17))
AXES = ('d50_vmaf', 'd50_neg', 'd50_ssim')
SHEET = 'TRANSCODIUM    /    CERTUSPRO-NX    /    AV1    /    854 × 480 AT 30 FPS'
RATE = '784 kb/s PAYLOAD   /   800 kb/s ASSUMED GROSS'


def read(p):
    return json.loads(p.read_text())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(rows, keys):
    result = {}
    for row in rows:
        index = tuple(row[k] for k in keys)
        require(index not in result, f'Duplicate measurement {index}')
        result[index] = row
    return result


class Ledger:
    """Require the same sources, selected hardware and measurement scopes."""
    def __init__(self, directory):
        self.directory = Path(directory)
        self.q, self.rx, self.clips, self.hw, self.sessions = {}, {}, {}, {}, {}
        for stem in ('control', 'final'):
            def load(k):
                return read(self.directory/f'{stem}_{k}.json')
            self.q[stem] = unique(load('summary'), ('arch', 'scope'))
            self.rx[stem] = unique(load('receiver'), ('arch', 'scope', 'process'))
            self.clips[stem] = unique(load('receiver_clips'), ('arch', 'scope', 'process', 'scene'))
            self.hw[stem] = unique(load('hardware'), ('arch',))
            self.sessions[stem] = unique((s for s in load('sessions') if s['scene'] != 'cam'), ('arch', 'scene'))
            require(set(self.sessions[stem]) == {(a, i) for a in CHIPS for i in IDS}, stem+' scenes')
            for a in CHIPS:
                chip = self.hw[stem][a,]
                family = 'radio' if stem=='final' else 'stretch'
                require(family in chip['route'], 'incorrect 11-position build')
                q = self.q[stem][a, 'full_suite']
                require(q['guarded'] and q['net_kbps'] == 784 and q['pace'] == '30 Hz', 'payload model')
                require(max(q['peak_completed_second'], q['peak_payload_second']) <= 98000, 'admission ceiling')
                require(q['image'] == chip['bitstream'], 'summary and hardware image mismatch')
                require(all(chip[s+'_ns'] >= 0 for s in ('setup_hot', 'setup_cold', 'hold_cold')), 'timing')
                require(all(self.sessions[stem][a, i]['entry'] == q['entry'] for i in IDS), 'mixed policies')
        self.raw_p95 = {}
        self.names = []
        for idx in IDS:
            group = [self.sessions[k][a, idx] for k in ('control', 'final') for a in CHIPS]
            require(len({(s['source_sha256'], s['input_sha256'], s['frames']) for s in group}) == 1,
                    f'Unmatched source {idx}')
            names = {self.clip(a, j, idx)['name'] for j in range(3) for a in CHIPS}
            require(len(names) == 1, f'Inconsistent name for {idx}')
            self.names.append(names.pop())
        for a in CHIPS:
            for j in range(3):
                for scope, ids in [('flight', IDS[:2]), ('suite', IDS)]:
                    row = self.receiver(a, j, 'holdout_'+scope)
                    for field in AXES:
                        values = [self.clip(a, j, idx)[field] for idx in ids]
                        require(all(0 <= v <= (1 if field == 'd50_ssim' else 100) for v in values), field)
                        require(abs(row[field]-mean(values)) < 1e-6, 'clip mean mismatch')

    def clip(self, a, j, idx, scope='holdout_clip'):
        stem, method = CASES[j]
        return self.clips[stem][a, scope, method, idx]

    def receiver(self, a, j, scope):
        stem, method = CASES[j]
        return self.rx[stem][a, scope, method]

    @staticmethod
    def p95(values):
        ordered = sorted(values)
        position = .95*(len(ordered)-1)
        i = int(position)
        return ordered[i]+(position-i)*(ordered[i+1]-ordered[i])

    def delays(self):
        # Match receiver_report.combine exactly. Each file starts a fresh service queue.
        pooled = {(a, scope, j): [] for a in CHIPS for scope in ('flight', 'suite') for j in range(3)}
        for stem, entries in self.sessions.items():
            for (a, idx), session in entries.items():
                d = self.directory.parent/session['file']
                checks = d/'verified.json'
                require(sha256(checks.read_bytes()).hexdigest() == session['receipts'], 'receipt changed')
                hashes = read(checks)
                def verified(name):
                    raw = (d/name).read_bytes()
                    require(sha256(raw).hexdigest() == hashes[name], f'Changed {d/name}')
                    return json.loads(raw)
                t, rx = verified('scores.json'), verified('receiver.json')
                require(rx['obu_sha256'] == session['bitstream_sha256'], 'receiver payload mismatch')
                require(t['selected'] == list(range(session['frames'])), 'incomplete replay')
                require(rx['av1_bps'] == 784000 and rx['params'][:8] == rx['current_params'],
                        'unmatched display or link settings')
                self.raw_p95[stem,a,idx] = self.p95(t['delay_ms'])
                for j, (case, method) in enumerate(CASES):
                    if case != stem:
                        continue
                    done, lag = 0.0, []
                    for arrive, tick, ns in zip(t['arrival_ms'], t['selected'], rx['elapsed_ns'][method], strict=True):
                        done = max(arrive, done) + ns/1e6
                        delay = done - tick*1000/30
                        lag.append(delay)
                        pooled[a, 'suite', j].append(delay)
                        if idx in IDS[:2]:
                            pooled[a, 'flight', j].append(delay)
                    require(abs(self.p95(lag)-self.clip(a,j,idx,'full_clip')['delay_p95']) < 1e-6,
                            'clip p95 mismatch')
        for (a, scope, j), v in pooled.items():
            row = self.receiver(a, j, 'full_'+scope)
            v.sort()
            require(len(v) == row['frames'], 'missing delay samples')
            for ms, key in [(0, 'late'), (5, 'after5')]:
                require(len(v)-bisect_right(v, 50-ms) == row[key], 'late count mismatch')
            pos = .95*(len(v)-1)
            i = int(pos)
            p95 = v[i]+(v[i+1]-v[i])*(pos-i)
            require(abs(p95-row['delay_p95']) < 1e-6, 'delay p95 mismatch')
        return pooled


def header(w, h, title, detail):
    b = Art()
    b.rect(0, 0, w, h, BG)
    b.rect(50, 34, 5, 25, TEAL, 2)
    b.mono(69, 55, SHEET, 20, TEAL)
    b.mono(w-52, 55, RATE, 20, NOTE, 'end')
    b.line(50, 77, w-50, 77, GRID, 1.5)
    b.txt(50, 132, title, 43, FG, fit=w-100)
    b.txt(52, 172, detail, 23, NOTE, bold=False, fit=w-104)
    return b


def export(directory, b, name, w, h, description):
    render(b, directory/name, w, h, 'Transcodium / CertusPro-NX / '+name, description)


def symbol(b, x, y, j, r=7):
    col = COLORS[j]
    if j == 0:
        b.add(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{BG}" stroke="{col}" stroke-width="2.8"/>')
    elif j == 1:
        b.path(f'M{x} {y-r} l{r} {r} l{-r} {r} l{-r} {-r} Z', col)
    else:
        b.add(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{col}"/>')


def curve(b, d, j, width):
    dash = (' stroke-dasharray="11 7"', '', '')[j]
    b.add(f'<path d="{d}" stroke="{COLORS[j]}" stroke-width="{width}" stroke-linejoin="round" fill="none"{dash}/>')


def legend(b, w, y):
    span = (w-100)/3
    for j, text in enumerate(LABEL):
        x = 54 + span*j
        curve(b, f'M{x} {y} h64', j, 4)
        symbol(b, x+32, y, j, 8)
        b.txt(x+82, y+8, text, 24, COLORS[j], fit=span-105)


def architecture(db, directory, which):
    w, h = 1920, 282+552*len(which)
    title = 'How the FPGA stores its previous AV1 picture'
    if len(which) == 1:
        title = ('A   /   On-chip memory only' if which[0]=='F' else 'B   /   External LPDDR4')
    b = header(w, h, title, 'Native I420 input   /   11 motion candidates per 16 × 16 block   /   Q160   /   One reference   /   98,000 AV1 bytes per rolling second')
    defs = (Path.home()/'.codex/skills/fpga-diagrams/assets/icons.svg').read_text()
    b.add(defs[defs.index('<defs>'):defs.index('</defs>')+7])
    def icon(x, y, kind):
        s = .81 if kind == 'pcie' else 2.6 if kind in ('source', 'forward', 'quant') else 2.0
        b.add(f'<use xlink:href="#icon-{kind}" transform="translate({x} {y}) scale({s})"/>')
    def block(x, y, width, title, row1, row2, kind, fill, color):
        b.rect(x, y, width, 124, fill, 11)
        icon(x+34, y+35, kind)
        b.txt(x+62, y+44, title, 24, color, fit=width-75)
        b.txt(x+17, y+80, row1, 21, FG, bold=False, fit=width-33)
        b.txt(x+17, y+107, row2, 21, NOTE, bold=False, fit=width-33)
    def arrow(x, y, z, color=BLUE):
        b.path(f'M{x} {y} H{z} m-11 -7 l11 7 l-11 7', stroke=color, w=2.8)
    for j, a in enumerate(which):
        q = db.q['final'][a, 'full_suite']
        item = db.hw['final'][a,]
        on = a=='F'
        tone = TEAL if on else ORANGE
        y = 203 + j*552
        b.rect(48, y, w-96, 531, BOX, 16)
        name = ('A   /   On-chip memory only' if on else 'B   /   External LPDDR4')
        if len(which) == 1:
            name = 'Read before overwrite' if on else 'Two LPDDR4 slots with write verification'
        b.txt(77, y+49, name, 31, tone, fit=830)
        route = item['route']
        b.mono(1839, y+47, f'{route}   /   Hot setup {item["setup_hot_ns"]:+.3f} ns   /   Cold hold {item["hold_cold_ns"]:+.3f} ns',
               21, NOTE, 'end', fit=885)
        b.rect(391, y+72, 1129, 309, INK, 13)
        b.mono(414, y+107, f'CERTUSPRO-NX    /    PCIe DMA {item["dma_MHz"]:g} MHz    /    AV1 {item["codec_MHz"]:.2f} MHz', 20, BLUE)
        b.mono(1494, y+107, '3,186 B TILE THRESHOLD', 19, ORANGE, 'end')
        block(77, y+132, 268, 'Host input', 'Native luma filter', 'Preserve U and V', 'source', '#163d40', TEAL)
        block(414, y+132, 267, 'PCIe + FIFO', '1,150,976 B in', '524,288 B out', 'pcie', INNER, BLUE)
        block(734, y+132, 350, 'Motion search', 'Luma SAD + vector cost', '±16 grid and ±32 lateral', 'forward', '#463325', ORANGE)
        block(1137, y+132, 357, 'AV1 encoder', 'Predict, code, reconstruct', '3,250 B packet target', 'quant', '#463325', ORANGE)
        block(1568, y+132, 273, 'Host output', 'Frame AV1 packets', 'Limit to 98,000 B/s', 'host', INNER, BLUE)
        for lo, hi in [(345,414), (681,734), (1084,1137), (1494,1568)]:
            arrow(lo, y+194, hi-4)
        b.mono(78, y+303, '0 reference bytes', 21, TEAL)
        b.mono(78, y+332, 'over PCIe', 21, TEAL)
        b.rect(414, y+294, 247, 65, '#302b4c', 10)
        b.txt(538, y+321, 'Search cache', 21, LILAC, 'middle')
        b.txt(538, y+347, 'Six block rows', 20, FG, 'middle', False)
        b.rect(734, y+294, 760, 65, '#302b4c', 10)
        b.mono(1114, y+321, 'LAST   /   EBR + large RAM' if on else 'AXI   /   256-bit reads and writes', 21, LILAC, 'middle')
        b.txt(1114, y+347, 'Recycle each block after its last read' if on else 'Compare readback before committing a picture', 20, FG, 'middle', False)
        b.path(f'M538 {y+294} v-19 H910 v-15 m-7 11 l7 -11 l7 11 M1317 {y+256} v34 m-7 -11 l7 11 l7 -11', stroke=LILAC, w=2.8)
        b.path(f'M734 {y+328} H665 m11 -7 l-11 7 l11 7', stroke=LILAC, w=2.8)
        if not on:
            arrow(1494, y+326, 1562, LILAC)
            b.path(f'M1507 {y+319} l-11 7 l11 7', stroke=LILAC, w=2.8)
            b.mono(1570, y+320, 'LPDDR4', 22, LILAC)
            b.txt(1570, y+347, 'Two picture slots', 21, FG, bold=False)
        else:
            b.txt(1568, y+316, 'One picture in place', 22, LILAC)
            b.txt(1568, y+345, 'No external RAM', 21, NOTE, bold=False)
        for k, (key, label, cap) in enumerate([('LUT4','LUT4',79872),('FF','Registers',79872),
                                             ('EBR','EBR',208),('LRAM','Large RAM',7),
                                             ('MULT18','18 × 18',156),('ACC54','ACC54',78)]):
            x = 78+k*298
            usage = item[key]
            require(0<=usage<=cap, 'capacity '+key)
            b.txt(x, y+423, label, 20, FG, fit=136)
            b.mono(x+270, y+423, f'{100*usage/cap:.1f}%', 21, tone, 'end')
            b.rect(x, y+440, 270, 11, GRID, 5)
            b.rect(x, y+440, 270*usage/cap, 11, tone, 5)
            b.mono(x, y+480, f'{usage:,} / {cap:,}', 20, NOTE)
        rate = q['logical_MBps'] if on else q['axi_MBps']
        b.mono(78, y+514, f'{rate:.2f} MB/s   /   '+('Logical reference traffic' if on else 'AXI data including readback'), 19, LILAC)
        b.mono(1839, y+514, f'Scene cuts + refresh every {q["cadence"]} pictures   /   {q["kbps"]:.2f} kb/s suite average', 19, NOTE, 'end')
    b.txt(50, h-38, 'No FPGA scaling. Each padded reference uses 487,424 bytes. Bars show mapped utilization. Traffic averages cover all 16 recordings.', 22, NOTE, bold=False, fit=w-100)
    name = 'architecture'+('' if len(which)==2 else '-'+which[0])
    export(directory, b, name, w, h, 'Native AV1 data path, memory traffic, timing slack and mapped device utilization.')


def radar(db, directory):
    w, h = 2010, 1350
    # Use the same linear radii for F and H, rounded outward to five rings.
    maxima = [max(db.clip(a, j, i)[key] for a in CHIPS for j in range(3) for i in IDS) for key in AXES]
    tops = [max(40, 5*math.ceil(maxima[0]/5)), max(30, 5*math.ceil(maxima[1]/5)), 1]
    for a in CHIPS:
        b = header(w, h, ARCH[a]+' at the 50 ms deadline',
                   'Reserved pictures from frame 540 onward   /   One spoke per recording   /   Linear radii   /   Higher scores reach farther')
        legend(b, w, 228)
        for p, (key, title, top) in enumerate(zip(AXES, ('VMAF','VMAF NEG','SSIM'), tops)):
            x, y, r = 360+p*645, 620, 236
            left = x-311
            b.rect(left, 269, 622, 785, BOX, 18)
            b.txt(left+30, 320, title, 31, FG)
            b.mono(left+592, 317, f'0 – {top}', 21, NOTE, 'end')
            for k in range(16):
                b.line(x, y, *point(k,x,y,r), GRID, 1.5)
                u, v = point(k,x,y,r+32)
                b.mono(u, v+8, IDS[k], 21, ORANGE if k<2 else FG, 'middle')
            for k in range(1,6):
                b.path(polygon([point(i,x,y,r*k/5) for i in range(16)]), stroke=GRID, w=1.7)
            for j in range(3):
                pts = [point(i,x,y,r*db.clip(a,j,idx)[key]/top) for i, idx in enumerate(IDS)]
                curve(b, polygon(pts), j, (5,4.5,2.9)[j])
                for i, (u,v) in enumerate(pts):
                    value = db.clip(a,j,IDS[i])[key]
                    b.add(f'<g><title>{escape(db.names[i])} · {LABEL[j]} · {value:.4f}</title>')
                    symbol(b, u, v, j, (8,7,4)[j])
                    b.end()
            b.mono(x, 927, 'Rings   '+'   '.join(f'{n*top/5:g}' for n in range(1,6)), 19, NOTE, 'middle')
            b.line(left+25, 950, left+597, 950, GRID)
            b.txt(left+28, 1009, 'Mean', 22, NOTE)
            for j in range(3):
                val = db.receiver(a,j,'holdout_suite')[key]
                u = left+156+146*j
                symbol(b, u, 1000, j, 8)
                b.mono(u+15, 1009, f'{val:.4f}' if top==1 else f'{val:.2f}', 24, COLORS[j])
        for k, title in enumerate(db.names):
            x, y = 57+(k//4)*488, 1111+(k%4)*44
            b.mono(x, y, IDS[k], 22, ORANGE if k<2 else NOTE)
            b.txt(x+48, y, title, 24, FG, bold=False, fit=420)
        b.txt(55, 1311, '01 and 02 are the flight clips. Means weight all 16 recordings equally. The two revised traces use the same AV1 packets.', 23, NOTE, bold=False)
        export(directory, b, 'radar-'+a, w, h, 'Three matched display paths with the 50 ms deadline on 16 reserved video segments.')


def signed(value):
    if abs(value) < .0005:
        return '0.00'
    return f'{value:+.3f}' if abs(value)<.005 else f'{value:+.2f}'


def changes(db, directory):
    w, h = 1960, 1236
    b = header(w, h, 'Where did the change in display quality come from?',
               'VMAF at 50 ms   /   Complete recordings   /   Bars show the total change from the previous sender and fixed filter')
    scale = math.ceil(max(abs(db.clip(a,2,i,'full_clip')['d50_vmaf']-db.clip(a,0,i,'full_clip')['d50_vmaf']) for a in CHIPS for i in IDS))
    scale = max(1, scale)
    for col, a in enumerate(CHIPS):
        left = 442+col*748
        b.rect(left, 206, 726, 888, BOX, 16)
        b.txt(left+25, 254, ARCH[a], 30, FG)
        b.mono(left+695, 252, '±'+str(scale)+' points', 21, NOTE, 'end')
        z = left+130
        for u, title, color in [(130,'Total Δ',NOTE),(308,'Previous',BLUE),(424,'Δ sender',ORANGE),
                                (555,'Δ filter',TEAL),(671,'Final',FG)]:
            b.mono(left+u, 303, title, 19, color, 'middle')
        b.line(left+19, 320, left+707, 320, GRID)
        b.line(z, 328, z, 1076, NOTE, 1.4)
        for k, idx in enumerate(IDS):
            y = 353+k*46.5
            if not col:
                b.mono(50,y+7,idx,21,ORANGE if k<2 else NOTE)
                b.txt(101,y+7,db.names[k],22,FG,bold=False,fit=317)
            if k in (2,6,10,14):
                b.line(left+19,y-24,left+707,y-24,GRID,1)
            old, fixed, adaptive = [db.clip(a,j,idx,'full_clip')['d50_vmaf'] for j in range(3)]
            change = adaptive-old
            wid = change*109/scale
            if wid:
                b.rect(z+min(0,wid), y-9, max(.6,abs(wid)), 18, TEAL if wid>0 else PINK, 3)
            for u, v, ink in [(352,f'{old:.2f}',BLUE),(478,signed(fixed-old),ORANGE),
                               (601,signed(adaptive-fixed),TEAL),(692,f'{adaptive:.2f}',FG)]:
                b.mono(left+u,y+7,v,22,ink,'end')
    b.txt(51, 1148, 'Δ sender compares both runs with the fixed filter. Δ filter switches the revised packets to adaptive filtering.', 23, NOTE, bold=False)
    b.txt(51, 1191, 'The center line is zero. Teal bars indicate higher VMAF. Pink bars indicate lower VMAF. Values are rounded independently.', 22, NOTE, bold=False)
    export(directory,b,'changes',w,h,'Per-clip display VMAF changes for the revised sender and the adaptive filter.')


def flight(db, directory):
    w, h = 1900, 1150
    b = header(w,h,'The two flight clips at a 50 ms deadline',
               'Bando and Freestyle Peak   /   Equal-clip quality means from frame 540 onward   /   Worst p95 and total late pictures over both complete flights')
    metrics = [(621, 'VMAF', '23.0 or more'), (863, 'VMAF NEG', None), (1105, 'SSIM', '0.690 or more'),
               (1418, 'Worst p95', 'Below 42 ms'), (1739, 'Late', 'Zero at 50 ms')]
    for x, name, target in metrics:
        b.txt(x, 239, name, 26, FG, 'end')
        if target:
            b.mono(x, 273, target, 20, NOTE, 'end')
    b.txt(72, 241, 'Display path', 26, FG)
    b.txt(72, 273, 'Targets apply to the filtered pictures', 19, NOTE, bold=False)
    for col,a in enumerate(CHIPS):
        y = 301+col*365
        b.rect(48, y, w-96, 347, BOX, 17)
        b.txt(79, y+46, ARCH[a], 30, FG)
        chip = db.q['final'][a, 'full_flight']
        b.mono(w-82, y+44, f'{chip["packets"]:,} pictures   /   Revised encoder {chip["kbps"]:.2f} kb/s   /   Refresh interval {chip["cadence"]} pictures', 20, NOTE, 'end')
        b.line(76,y+65,w-80,y+65,GRID)
        for j in range(4):
            v = y+110+66*j
            if j == 0:
                color, title = NOTE, 'Revised · before filter'
                q = db.q['final'][a,'holdout_flight']
                t = chip
                worst = max(db.raw_p95['final', a, i] for i in IDS[:2])
                b.line(76, v+22, w-80, v+22, GRID)
            else:
                color, title = COLORS[j-1], SHORT[j-1]
                q = db.receiver(a,j-1,'holdout_flight')
                t = db.receiver(a,j-1,'full_flight')
                worst = max(db.clip(a,j-1,i,'full_clip')['delay_p95'] for i in IDS[:2])
                symbol(b, 96, v-8, j-1, 8)
            b.txt(121,v,title,25,color)
            values = (f'{q["d50_vmaf"]:.2f}', f'{q["d50_neg"]:.2f}', f'{q["d50_ssim"]:.4f}',
                      f'{worst:.3f} ms', f'{t["late"]:,}')
            meets = (q['d50_vmaf']>=23, None, q['d50_ssim']>=.69, worst<42, t['late']==0)
            for (x,_,target), label, ok in zip(metrics,values,meets):
                b.mono(x, v, label, 28, FG if j else NOTE, 'end')
                if j and target:
                    b.rect(x+19,v-22,7,25,TEAL if ok else PINK,3)
    b.rect(54,1049,7,23,TEAL,3)
    b.txt(75,1068,'Meets target',22,FG)
    b.rect(289,1049,7,23,PINK,3)
    b.txt(310,1068,'Misses target',22,FG)
    b.txt(571,1068,'All paths include modeled AV1 serialization. Filtered paths include measured filter time.',22,NOTE,bold=False)
    b.txt(50,1111,'Timing starts at the scheduled source tick and excludes capture, RF transport, decoding and panel scanout.',22,NOTE,bold=False)
    export(directory,b,'flight',w,h,'Quality, p95 delay and late pictures on the two flights against the predeclared targets.')


def delay(db, directory, pooled):
    w, h = 1940, 1450
    b = header(w,h,'How many pictures would arrive after 50 ms?',
               'Complete recordings   /   Fraction late as fixed delay is added after filtering   /   Lower is better')
    legend(b,w,218)
    rows = []
    for ai, a in enumerate(CHIPS):
        for col, scope in enumerate(('flight', 'suite')):
            x, y = 49+929*col, 261+546*ai
            x0, y0, dx, dy = x+104, y+331, 753, 241
            b.rect(x,y,910,527,BOX,16)
            name = 'Both flights' if scope=='flight' else 'All 16 recordings'
            b.txt(x+26,y+46,ARCH[a]+'   /   '+name,28,FG)
            count = len(pooled[a,scope,0])
            b.mono(x+880,y+44,f'{count:,} pictures',20,NOTE,'end')
            for tick in range(6):
                v = y0-dy*tick/5
                b.line(x0,v,x0+dx,v,GRID,1.4)
                b.mono(x0-12,v+6,f'{20*tick}%',19,NOTE,'end')
                u = x0+dx*tick/5
                b.line(u,y0-dy,u,y0,GRID,1.2)
                b.mono(u,y0+29,f'+{3*tick} ms',19,NOTE,'middle')
            b.mono(x+30,y+407,'Extra delay',19,NOTE)
            for p, ms in enumerate((0,3,5,8,10,12)):
                b.mono(x+304+p*108,y+407,f'+{ms} ms',19,NOTE,'middle')
            for j,(stem,method) in enumerate(CASES):
                v = pooled[a,scope,j]
                require(len(v)==count, 'delay count')
                pts = []
                for k in range(151):
                    ms = k/10
                    late = count-bisect_right(v,50-ms)
                    rows.append(dict(scope=scope,arch=a,experiment=stem,process=method,extra_ms=ms,
                                     pictures=count,late=late,late_pct=100*late/count))
                    pts.append((x0+dx*k/150,y0-dy*late/count))
                curve(b,'M'+' L'.join(f'{u:.2f} {z:.2f}' for u,z in pts),j,(4.5,5,3)[j])
                for k in range(12+4*j,149,25):
                    symbol(b,*pts[k],j,(6,6,5)[j])
                vpos = y+439+j*33
                b.mono(x+30,vpos,SHORT[j],19,COLORS[j])
                for p, ms in enumerate((0,3,5,8,10,12)):
                    late = count-bisect_right(v,50-ms)
                    b.mono(x+304+p*108,vpos,f'{late:,}',20,COLORS[j],'middle')
    b.txt(52,1377,'Tables count late pictures. Each curve uses the measured filter times, a separate receiver queue and a 98-byte/ms serialization model.',22,NOTE,bold=False,fit=w-104)
    b.txt(52,1417,'The added delay is hypothetical. The model excludes sensor, RF, decoder and display scanout latency.',22,NOTE,bold=False)
    export(directory,b,'delay',w,h,'Sensitivity of the 50 ms picture deadline to additional delay after the display filter.')
    with (directory/'delay.csv').open('w',newline='') as f:
        writer = csv.DictWriter(f,fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def main(directory=D):
    db = Ledger(directory)
    pooled = db.delays()
    # Export to a temporary sibling so an incomplete ledger or failed renderer
    # never mixes test images with an existing report.
    with TemporaryDirectory(dir=db.directory) as tmp:
        folder = Path(tmp)
        for chips in (CHIPS, ('F',), ('H',)):
            architecture(db,folder,chips)
        radar(db,folder)
        changes(db,folder)
        delay(db,folder,pooled)
        flight(db,folder)
        for p in folder.iterdir():
            p.replace(db.directory/p.name)


if __name__ == '__main__':
    main()
