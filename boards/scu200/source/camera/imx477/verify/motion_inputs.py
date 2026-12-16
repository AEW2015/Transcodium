"""Generate a deterministic transit clip or inspect a paired J31 archive offline."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct

import numpy as np

WIDTH, HEIGHT, CODED = 1920, 1080, 1088
BYTES = WIDTH*CODED*3//2
FRAMES = 96
SEED = 477
STAGES = ('Crossing', 'Occlusion', 'Fast pan', 'Exposure')


def color(r, g, b):
    """BT.709 studio range. The coefficients sum to 219, 0 and 0 codes."""
    return (16 + (46559*r + 156629*g + 15812*b + 127500)//255000,
            128 + (-25664*r - 86336*g + 112000*b + 127500)//255000,
            128 + (112000*r - 101730*g - 10270*b + 127500)//255000)


def disc(image, x, y, radius, paint):
    ys, xs = np.ogrid[-radius:radius+1, -radius:radius+1]
    patch = image[y-radius:y+radius+1, x-radius:x+radius+1]
    patch[xs*xs+ys*ys <= radius*radius] = paint


def landscape():
    # Camera motion exposes the scene beyond the right edge. Every object
    # is defined in integer coordinates. No fonts or image assets are inputs.
    sky = np.empty((HEIGHT, 3000, 3), np.uint8)
    blue, gold = np.array(color(43, 130, 169)), np.array(color(255, 213, 147))
    d = np.minimum(520, np.arange(HEIGHT))[:, None, None]
    sky[:] = ((520-d)*blue + d*gold + 260)//520
    disc(sky, 1420, 224, 139, color(255, 242, 194))
    for x, y, w in ((64, 190, 300), (98, 164, 210), (730, 72, 190),
                    (652, 92, 364), (1750, 130, 311), (1840, 104, 150)):
        sky[y:y+26, x:x+w] = color(240, 221, 192)
    for k, shade in enumerate(((112, 145, 157), (71, 108, 137))):
        for j, x in enumerate(range(0, 3000, 137)):
            top = 218 + k*120 + ((j*j*17+31*j+23*k) % 140)
            sky[top:800, x:x+122] = color(*shade)
            sky[top-12:top, x+11:x+100] = color(*shade)
            for col in range(x+10, x+115, 22):
                sky[top+15:720:23, col:col+11] = color(255, 228, 148)
                for y in range(top+16, 720, 23):
                    sky[y:y+10, col:col+11] = color(161, 184, 186) if (y+col)%7 else color(252, 198, 126)
    return sky


def railway():
    track = np.empty((HEIGHT-632, 3000, 3), np.uint8)
    track[:] = color(19, 46, 65)
    track[:198] = color(44, 90, 106)
    track[198:240] = color(202, 163, 106)
    track[246:258] = color(169, 184, 177)
    track[278:288] = color(104, 126, 127)
    for x in range(0, 3000, 90):
        track[258:278, x:x+48] = color(126, 75, 59)
        track[320:, x:x+5] = color(44, 78, 87)
    for x in range(0, 3000, 180):
        track[302:314, x:x+116] = color(245, 179, 48)
    return track


def vehicle():
    # A stepped nose, high-contrast vents and a moving slanted-edge target.
    train = np.zeros((420, 1540, 3), np.uint8)
    ink, coral = color(22, 42, 66), color(218, 67, 37)
    cream, yellow = color(255, 241, 202), color(255, 178, 32)
    ys, xs = np.ogrid[:420, :1540]
    body = (ys < 368) & (xs < 1538) & (xs*2 < 2640 + ys*3) & (xs+ys < 1840)
    train[:368] = cream
    train[212:334] = coral
    train[263:279] = yellow
    train[334:] = ink
    train[:17] = coral
    train[58:182] = ink
    for x in range(42, 1380, 179):
        train[72:168, x:x+144] = color(36, 123, 146)
        train[72:82, x:x+144] = color(23, 88, 116)
        for y in range(84, 168):
            start = x+102-(y-84)
            train[y, start:start+15] = color(126, 200, 197)
            train[y, start+24:start+31] = color(126, 200, 197)
    for x in (228, 944):
        train[34:334, x:x+138] = ink
        train[40:334, x+6:x+132] = yellow
        train[72:181, x+17:x+121] = ink
        train[40:334, x+66:x+71] = ink
    for x, period in ((414, 4), (552, 7), (690, 11), (828, 15)):
        for a in range(x, x+99, period):
            train[228:314, a:a+period//2] = ink
    board = train[222:316, 1140:1360]
    i, j = np.indices(board.shape[:2])
    board[:] = cream
    board[((i//8 + (j+i//3)//8) & 1) != 0] = ink
    disc(train, 1490, 209, 25, yellow)
    disc(train, 1490, 209, 16, cream)
    for x in (154, 323, 1106, 1275):
        disc(train, x, 373, 46, ink)
        disc(train, x, 373, 33, color(132, 171, 176))
        disc(train, x, 373, 22, ink)
    return train, body


def frames():
    """96 original frames, 30 Hz. Scenario transitions occur at 24, 48 and 72."""
    sky, track = landscape(), railway()
    train, mask = vehicle()
    # Include the dark wheel rims outside the body silhouette.
    yy, xx = np.ogrid[:420, :1540]
    for wheel in (154, 323, 1106, 1275):
        mask |= (yy-373)**2 + (xx-wheel)**2 <= 46**2
    noise = np.random.PCG64(SEED)
    for index in range(FRAMES):
        pan = min(24, max(0, index-47))*36
        image = sky[:, pan//3:pan//3+WIDTH].copy()
        image[632:] = track[:, pan:pan+WIDTH]
        x = -1190 + index*38 - pan
        left, right = max(0, -x), min(train.shape[1], WIDTH-x)
        out = image[466:886, x+left:x+right]
        np.copyto(out, train[:, left:right], where=mask[:, left:right, None])
        # Foreground girders cross the vehicle. The passing slots uncover
        # a different section of the windows and vents on every frame.
        for origin in (1950, 2670, 3390, 4110, 4830):
            post = origin - min(24, max(0, index-23))*56 - pan*2
            if post < -124 or post >= WIDTH:
                continue
            for a, b, shade in ((0, 124, (16, 31, 49)), (9, 25, (79, 111, 128)),
                                (89, 103, (41, 70, 88))):
                image[:, max(0, post+a):max(0, post+b)] = color(*shade)
            for y in range(885, 1008):
                x0 = post+21+(1008-y)//3
                image[y, max(0,x0):max(0,x0+47)] = color(234, 165, 38)
        gain = 256-min(8, max(0, index-71), max(0, 95-index))*21
        luma = image[:, :, 0].astype(np.int32)
        if gain != 256:
            # Fixed-seed sensor-like perturbation, without changing the
            # camera input's frame alignment or adding noise to the padding.
            rand = noise.random_raw((HEIGHT, WIDTH//8)).astype('<u8', copy=False).view('u1')
            luma = 16+((luma-16)*gain+128)//256 + ((rand.astype(np.int32)*9)>>8)-4
        y = np.full((CODED, WIDTH), 128, np.uint8)
        y[:HEIGHT] = np.clip(luma, 16, 235)
        uv = np.full((2, CODED//2, WIDTH//2), 128, np.uint8)
        c = image[:, :, 1:].astype(np.int32)
        avg = (c[::2,::2]+c[::2,1::2]+c[1::2,::2]+c[1::2,1::2]+2)//4
        uv[:, :HEIGHT//2] = (128+((avg-128)*gain+128)//256).transpose(2,0,1)
        yield y.tobytes()+uv.tobytes()


def sample(raw, previous):
    if len(raw) != BYTES:
        raise ValueError('Incomplete 1920x1088 I420 frame')
    n = CODED*WIDTH
    if (raw[HEIGHT*WIDTH:n] != b'\x80'*(8*WIDTH) or
            any(raw[end-2*WIDTH:end] != b'\x80'*(2*WIDTH) for end in (n+n//4, BYTES))):
        raise ValueError('Non-neutral I420 padding')
    y = np.frombuffer(raw, np.uint8, WIDTH*HEIGHT).reshape(HEIGHT, WIDTH).astype(np.int16)
    result = dict(mean_y=round(float(y.mean()), 4), sha256=sha256(raw).hexdigest())
    if previous is not None:
        delta = np.abs(y-previous)
        result.update(mad_y=round(float(delta.mean()), 5),
                      changed_pct=round(100*float((delta >= 16).mean()), 5))
    return y, result


def summary(rows):
    values = [r['mad_y'] for r in rows if 'mad_y' in r]
    areas = [r['changed_pct'] for r in rows if 'changed_pct' in r]
    return dict(differences=len(values), mean_mad_y=round(float(np.mean(values)), 4),
                mean_changed_pct=round(float(np.mean(areas)), 4),
                peak_changed_pct=max(areas), peak_mad_y=max(values))


def inspect(recording, out):
    """Validate retained camera pairs, storing only hashes and measurements."""
    meta = json.loads((recording/'manifest.json').read_text())
    inputs = meta['frames']
    hz, count = 187500000, len(inputs)
    if (meta['schema_version'] != 2 or meta['time_base'] != [1, hz] or
            meta['av1_recorded_frames'] != count or count < 2):
        raise ValueError('Expected complete sensor-timed schema 2 recording')
    first = inputs[0]
    previous, rows, digest = None, [], sha256()
    with ((recording/'reference.i420').open('rb') as src,
          (recording/'camera-fpga-av1.ivf').open('rb') as ivf,
          (recording/'pairs.jsonl').open() as pairs):
        if ivf.read(32) != struct.pack('<4sHH4sHHIIII', b'DKIF', 0, 32, b'AV01',
                                      WIDTH, CODED, hz, 1, count, 0):
            raise ValueError('Bad camera IVF header')
        for i, row in enumerate(inputs):
            pair = json.loads(pairs.readline())
            raw = src.read(BYTES)
            previous, stats = sample(raw, previous)
            digest.update(raw)
            sid, size = row['frame_id'], row['av1_packet_bytes']
            if not (first['frame_id']+i == sid == pair['sensor_frame_id'] ==
                    pair['raw_frame_id'] == pair['av1_frame_id']
                    and first['epoch'] == row['epoch'] == pair['epoch']
                    and pair['type'] == 'pair' and pair['av1_complete']
                    and pair['raw_complete'] and row['av1_recorded']
                    and row['reference_offset'] == BYTES*i and pair['raw_bytes'] == BYTES
                    and stats['sha256'] == pair['raw_sha256']
                    and hz == row['capture_timestamp_hz']
                    and row['pts'] == row['capture_timestamp'] - first['capture_timestamp']
                    and (i == 0 or row['pts'] > inputs[i-1]['pts'])
                    and size == pair['av1_bytes'] > 0
                    and ivf.read(12) == struct.pack('<IQ', size, row['pts'])
                    and len(ivf.read(size)) == size):
                raise ValueError(f'Inconsistent camera pair at {i}')
            rows.append(dict(index=i, sensor_id=sid, **stats))
        totals = json.loads(pairs.readline())
        if (totals != dict(type='summary', **meta['counters']) or totals['decoded'] != count
                or any(totals[k] for k in ('capture_drops','pairing_drops','sensor_id_gaps'))
                or src.read(1) or ivf.read(1) or pairs.read(1)):
            raise ValueError('Incomplete camera pairs or unexpected trailing data')
    report = dict(source=recording.name, frames=count, fps=(count-1)*hz/inputs[-1]['pts'],
                  sha256=digest.hexdigest(), **summary(rows), rows=rows)
    if count >= FRAMES:
        # Exclude changes against the unseen picture just before each clip.
        pct = [r['changed_pct'] for r in rows[1:]]
        windows = np.convolve(pct, np.ones(FRAMES-1), mode='valid')/(FRAMES-1)
        report['most_active'] = dict(start=int(windows.argmax()), count=FRAMES,
                                      mean_changed_pct=round(float(windows.max()), 4))
    out.mkdir(parents=True, exist_ok=False)
    (out/'motion.json').write_text(json.dumps(report, indent=2)+'\n')
    print('VERIFIED', recording.name, report['sha256'], report['mean_mad_y'],
          report['mean_changed_pct'], report.get('most_active'))


def thumbnail(raw, label):
    import cv2
    im = np.frombuffer(raw, np.uint8)
    n = WIDTH*CODED
    y = im[:n].reshape(CODED, WIDTH)[:HEIGHT]
    u, v = im[n:].reshape(2, CODED//2, WIDTH//2)[:, :HEIGHT//2]
    pixels = cv2.merge([cv2.resize(p, (384,216), interpolation=cv2.INTER_AREA) for p in (y,u,v)])
    matrix = np.array([[1.16438,2.1124,0], [1.16438,-.21325,-.53291], [1.16438,0,1.79274]], np.float32)
    conversion = np.column_stack((matrix, -matrix @ np.array([16,128,128],np.float32)))
    tile = np.full((256,400,3), (37,27,20), np.uint8)
    cv2.transform(pixels, conversion, dst=tile[8:224,8:392])
    cv2.putText(tile, label, (10,247), cv2.FONT_HERSHEY_SIMPLEX,.54,(234,226,212),1,cv2.LINE_AA)
    return tile


def generate(out, sheet):
    out.mkdir(parents=True, exist_ok=False)
    previous, rows, digest, tiles = None, [], sha256(), []
    with (out/'reference.i420').open('xb') as stream:
        for i, raw in enumerate(frames()):
            stream.write(raw)
            digest.update(raw)
            previous, stats = sample(raw, previous)
            rows.append(dict(index=i, **stats))
            if sheet and i%24 in (2, 12, 21):
                tiles.append(thumbnail(raw, f'{STAGES[i//24]}    /    {i:02d}'))
    report = dict(source='Generated transit sequence', seed=SEED, frames=FRAMES, fps=30,
                  format='1920x1088 I420 8-bit BT.709 limited, 1920x1080 visible',
                  sha256=digest.hexdigest(), **summary(rows),
                  stages={stage:summary(rows[j*24:j*24+24]) for j, stage in enumerate(STAGES)},
                  rows=rows)
    (out/'motion.json').write_text(json.dumps(report, indent=2)+'\n')
    if sheet:
        import cv2
        canvas = np.vstack([np.hstack(tiles[k:k+3]) for k in range(0, 12, 3)])
        if not cv2.imwrite(str(out/'contact.jpg'), canvas, [cv2.IMWRITE_JPEG_QUALITY, 93]):
            raise OSError('Failed to write contact sheet')
    print('GENERATED', out, report['sha256'], report['mean_mad_y'], report['mean_changed_pct'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='New output directory')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--sheet', action='store_true', help='Also write a JPEG contact sheet using OpenCV')
    mode.add_argument('--recording', type=Path, help='Inspect a paired AV1 archive instead of generating')
    args = parser.parse_args()
    if args.recording:
        inspect(args.recording, args.output)
    else:
        generate(args.output, args.sheet)
