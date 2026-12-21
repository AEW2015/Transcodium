#!/usr/bin/env gjs
// Render at the IEEE two-column width. SVG coordinates are in half-points.
const {GLib, Rsvg} = imports.gi;
const Cairo = imports.cairo;
const width = 1008;
const height = 652;
const out = ARGV[0] || GLib.path_get_dirname(imports.system.programPath) + '/architecture';
const ink = '#14273a';
const mute = '#384b5e';
const rule = '#8090a0';
const input = ['#eaf6f2', '#226150'];
const codec = ['#f9f2e3', '#78551d'];
const upper = ['#edf3fa', '#285480'];
const pilot = ['#f5eef9', '#6b3c7e'];
const gray = ['#f2f5f7', '#526979'];
const m = new Cairo.Context(new Cairo.ImageSurface(Cairo.Format.ARGB32, 1, 1));
const parts = [
  '<svg xmlns="http://www.w3.org/2000/svg" width="7in" height="4.52777778in" viewBox="0 0 1008 652">',
  '<title>Z-S5 four-lane AV1 hardware and split host delivery</title>',
  '<desc>One tiled I420 stream crosses into the codec clock, where three preparation paths feed four AV1 lanes. Shared transforms service each lane. The upper and pilot byte streams cross separately into DMA and return to the same host over one PCIe x4 link.</desc>',
  '<defs><marker id="arrow" viewBox="0 0 6 6" refX="5.5" refY="3" markerWidth="6" markerHeight="6" orient="auto-start-reverse" markerUnits="userSpaceOnUse"><path d="M0 0 L6 3 L0 6 z" fill="#22394c"/></marker></defs>',
];

function esc(s) {
    return s.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
}

function box(x, y, w, h, fill, stroke = 'none', radius = 0) {
    if (x < 0 || y < 0 || x + w > width || y + h > height)
        throw new Error('Outside canvas: ' + [x, y, w, h]);
    parts.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${radius}" fill="${fill}" stroke="${stroke}"/>`);
}

function label(x, y, text, size, {bold = false, align = 'start', available = width, color = ink} = {}) {
    m.selectFontFace('DejaVu Sans', Cairo.FontSlant.NORMAL,
                    bold ? Cairo.FontWeight.BOLD : Cairo.FontWeight.NORMAL);
    m.setFontSize(size);
    const extent = m.textExtents(text);
    const span = extent.xAdvance;
    const left = align === 'middle' ? x - span / 2 : align === 'end' ? x - span : x;
    if (span > available || left < 0 || left + span > width || y - size < 0 || y + 4 > height)
        throw new Error(`Label exceeds slot: "${text}" (${span} > ${available} at ${x}, ${y})`);
    parts.push(`<text x="${x}" y="${y}" text-anchor="${align}" fill="${color}" font-family="DejaVu Sans" font-size="${size}" font-weight="${bold ? 700 : 400}">${esc(text)}</text>`);
}

function block(x, y, w, h, colors, title, lines = [], options = {}) {
    box(x, y, w, h, colors[0], colors[1], 5);
    const center = x + w / 2;
    label(center, y + 21, title, options.titleSize || 15, {
        bold: true, align: 'middle', available: w - 10, color: colors[1]
    });
    lines.forEach((line, i) => {
        label(center, y + 41 + 17 * i, line, options.detailSize || 13.5,
              {align: 'middle', available: w - 10, color: ink});
    });
    if (lines.length && 45 + 17 * (lines.length - 1) > h)
        throw new Error('Block too short: ' + title);
}

function path(d, {arrow = true, dashed = false, both = false, color = '#22394c'} = {}) {
    parts.push(`<path d="${d}" fill="none" stroke="${color}" stroke-width="1.6" stroke-linejoin="round"${dashed ? ' stroke-dasharray="5 4"' : ''}${arrow ? ' marker-end="url(#arrow)"' : ''}${both ? ' marker-start="url(#arrow)"' : ''}/>`);
}

function dot(x, y) {
    parts.push(`<circle cx="${x}" cy="${y}" r="2.25" fill="#22394c"/>`);
}

box(0, 0, width, height, 'white');
label(10, 27, 'Z-S5  |  Four AV1 lanes on CertusPro-NX LFCPNX-100', 21, {bold: true});
label(998, 27, 'Split transport', 16, {align:'end', color:mute});

box(166, 46, 672, 546, '#ffffff', ink, 8);
box(179, 174, 467, 401, '#fbfcfd', rule, 6);
box(686, 62, 138, 115, '#f8fafc', rule, 6);
box(10, 62, 142, 141, '#f8fafc', rule, 6);
box(852, 62, 146, 513, '#f8fafc', rule, 6);
label(24, 87, 'Linux host', 16, {bold:true});
label(925, 87, 'Same Linux host', 14, {bold:true, align:'middle', available:134});
label(196, 73, 'FPGA', 16, {bold:true});
label(755, 90, 'DMA · 250 MHz', 15, {bold:true, align:'middle', available:130});
label(623, 195, 'Codec · 83⅓ MHz', 15.5, {bold:true, align:'end'});

block(22, 100, 118, 87, input, '1080p I420', ['Live or replay', '64×64 SB tiling']);
block(696, 107, 118, 66, input, 'DMA ingress', ['Tiled Y, U, V', 'Staging · 4 EBR']);
path('M140 133 H158 V81 H682 V112 H696');

block(202, 101, 204, 62, input, 'Pixel FIFO', ['33 b × 1,024 · 2 EBR']);
block(432, 101, 216, 62, gray, 'Descriptor FIFO', ['128 b × 4 · ID and ticks']);
path('M696 124 H648');
path('M696 146 H672 V94 H304 V101');
label(493, 72, 'PCIe ×4 · same endpoint for all transfers', 14, {align:'middle', available:317, color:mute});

block(195, 218, 437, 53, input, 'Shared I420 broadcast', ['Shared ready · block-row delivery']);
path('M304 163 V218');
path('M540 163 V218');

block(195, 296, 208, 65, input, '1080p shared pixels', ['Strip store · 4 EBR']);
block(414, 296, 103, 65, input, '2⁄3 scaler', ['146 EBR']);
block(529, 296, 103, 65, input, '½ scaler', ['4 LRAM']);
path('M299 271 V296');
path('M465 271 V296');
path('M580 271 V296');

const columns = [195, 305, 415, 525];
const streams = [
  ['8 Mb/s', ['1920×1080', 'Q = 96 / 160']],
  ['6 Mb/s', ['1920×1080', 'Q = 120 / 160']],
  ['4 Mb/s', ['1280×720', 'Q = 112 / 160']],
  ['2 Mb/s pilot', ['960×540', 'Q = 120 / 160']],
];
columns.forEach((x, i) => block(x, 387, 107, 70, codec, ...streams[i], {titleSize:14.5}));
path('M248 361 V387');
path('M358 361 V387');
path('M466 361 V387');
path('M580 361 V387');
box(195, 501, 437, 58, codec[0], codec[1], 5);
label(206, 520, 'Shared forward DCT, quant/dequant, inverse DCT', 14.5, {bold:true, color:codec[1]});
label(206, 541, 'Round-robin forward and inverse grants · lane-tagged results', 13.5, {available:420});
label(195, 570, 'Per lane · prediction, rate control, entropy coding · 11 EBR', 11.7,
      {available:440});
columns.forEach((x) => path(`M${x + 25} 457 V501`, {dashed:true, both:true}));

// The mux tracks the pilot tile's completion while omitting its bytes.
// Break the upper bus at unrelated vertical transform-service links.
path('M276 457 V472 H327 M334 472 H437 M444 472 H547 M554 472 H656 V443 M656 433 V251 H666');
path('M386 457 V472', {arrow:false}); dot(386, 472);
path('M496 457 V472', {arrow:false}); dot(496, 472);
path('M632 425 H648 V438 H666');

label(745, 196, 'Codec egress', 15, {bold:true, align:'middle'});
block(666, 210, 158, 74, upper, 'Upper tile mux', ['3 upper tiles · 8 EBR', 'Pilot bytes skipped']);
block(666, 301, 158, 74, upper, 'Upper queue + CDC', ['8,192 words · 1 LRAM', 'FIFO · 65 b × 32'], {titleSize:12.5});
path('M745 284 V301');

block(666, 409, 158, 74, pilot, 'Pilot pack + CDC', ['8,192 words · 1 LRAM', 'FIFO · 73 b × 32']);
block(696, 490, 118, 76, pilot, 'Pilot DMA TX', ['250 MHz', 'Prefix + commit'], {titleSize:14, detailSize:12});
path('M745 483 V490');

block(864, 222, 122, 87, upper, 'Upper return', ['Parse DMA data', 'Frame + decode', '3 upper streams'], {titleSize:14.5, detailSize:11.8});
box(696, 381, 128, 24, upper[0], upper[1], 5);
label(760, 398, 'Upper DMA TX', 14, {align:'middle', bold:true, color:upper[1], available:119});
path('M745 375 V381');
path('M824 393 H844 V265 H864');

block(864, 398, 122, 154, pilot, 'Pilot return', ['512 B prefixes', 'Pace at 2 Mb/s', 'Verify commit', 'Frame AV1', 'Decode pilot'], {titleSize:14.5, detailSize:12});
path('M814 534 H864');
label(925, 566, 'dav1d receiver', 13.5, {align:'middle', color:pilot[1]});

path('M10 608 H998', {arrow:false, color:rule});
label(10, 629, 'Routed Z-S5  ·  57,577 LUT4  ·  208/208 EBR  ·  6/7 LRAM  ·  170/312 MULT9', 14.5,
      {bold:true, available:700});
label(998, 629, 'No external encoder memory', 14.5, {align:'end', available:245, color:mute});
label(10, 646, 'Native rate targets and visible dimensions at 30 fps. Dashed links show shared arithmetic requests and results.', 12.5,
      {color:mute, available:997});
parts.push('</svg>');
GLib.file_set_contents(out + '.svg', parts.join('\n'));
const rsvg = Rsvg.Handle.new_from_file(out + '.svg');
const viewport = new Rsvg.Rectangle({x: 0, y: 0, width, height});
const pdf = new Cairo.PDFSurface(out + '.pdf', width / 2, height / 2);
const context = new Cairo.Context(pdf);
context.scale(0.5, 0.5);
if (!rsvg.render_document(context, viewport)) throw new Error('SVG render failed');
context.showPage();
pdf.finish();
const [, , errors, code] = GLib.spawn_command_line_sync(
    'pdftocairo -png -singlefile -r 300 ' + GLib.shell_quote(out + '.pdf') + ' ' + GLib.shell_quote(out));
if (code !== 0) throw new Error(new TextDecoder().decode(errors));
