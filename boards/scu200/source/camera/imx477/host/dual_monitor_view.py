"""Aligned decoded AV1 and AV2 views with a shared five-second rate scale."""
import cv2
import numpy as np

from av2_monitor_view import _CONVERT, _FONT, _INK, _MINT, _MUTED, _SKY, _text
from cam8 import PROFILES_BY_NAME

_NAMES = {word: name for name, word in PROFILES_BY_NAME.items()}


def _picture(output, decoded):
    raw = np.frombuffer(decoded, np.uint8)
    y = raw[:2073600].reshape(1080, 1920)
    u, v = raw[2073600:].reshape(2, 540, 960)
    planes = [cv2.resize(p, (640, 360), interpolation=cv2.INTER_AREA) for p in (y, u, v)]
    cv2.transform(cv2.merge(planes), _CONVERT, dst=output)


def _trace(canvas, history, keys, k, x, top, color):
    y, w, h = 101, 192, 37
    _text(canvas, f'0 - {top:g} Mb/s', x, y-47, .44, _MUTED)
    _text(canvas, '5 s', x+w-25, y-47, .44, _MUTED)
    for row in (y-h, y-h//2, y):
        cv2.line(canvas, (x, row), (x+w, row), (67, 54, 41))
    # Each tick marks the start of a new reference. The first key has
    # no rate yet, so align marks and rates from the newest frame.
    for age, flags in enumerate(reversed(keys)):
        if flags[k]:
            mark = x+w-round(age*w/149)
            cv2.line(canvas, (mark, y-h), (mark, y+4), (85, 189, 245), 1, cv2.LINE_AA)
    if history:
        points = np.array([(x+w-round(i*w/149), y-round(v[k]*h/top))
                           for i, v in enumerate(reversed(history))], dtype=np.int32)
        cv2.polylines(canvas, [points], False, color, 2, cv2.LINE_AA)
        cv2.circle(canvas, tuple(points[0]), 3, color, -1, cv2.LINE_AA)


def panel(left, right, *, sensor_id, fps, mbps, vmaf, lag, history, keys, packet_bytes, sampled=False,
          peak_30_mbps=(None, None), peak_packet_bytes=None, score_error=None, status='LIVE', profile=None):
    """JPEG, with both decodes shown uncropped at the same spatial scale."""
    canvas = np.empty((480, 1280, 3), np.uint8)
    _picture(canvas[120:, :640], left)
    _picture(canvas[120:, 640:], right)
    bar = canvas[:120]
    bar[:] = (36, 26, 19)
    bar[:36] = (49, 36, 26)
    cv2.line(bar, (640, 36), (640, 118), (80, 62, 49))
    live = _MINT if status == 'LIVE' else _SKY
    cv2.circle(bar, (22, 18), 5, live, -1, cv2.LINE_AA)
    _text(bar, status, 37, 24, .56, live, 2)
    name = _NAMES.get(profile)
    title = f'J31  /  AV2 {name}  /  #{sensor_id}' if name else f'J31   /   Frame {sensor_id}'
    width = cv2.getTextSize(title, _FONT, .52, 1)[0][0]
    _text(bar, title, 132, 24, .52 * min(1, 285 / width), _INK)
    rate = '--' if fps is None else f'{fps:.3f}'
    _text(bar, f'Sensor   {rate} fps', 433, 24, .52, _INK)
    if score_error:
        note = 'VMAF unavailable'
    elif lag is None:
        note = 'VMAF warming up'
    else:
        suffix = 'frame' if lag == 1 else 'frames'
        note = f'Score lag   {lag} {suffix}'
    _text(bar, note, 682, 24, .52, _INK)
    if mbps[0] and mbps[1] is not None:
        change = 100*(mbps[1]/mbps[0]-1)
        _text(bar, f'AV2 RATE  {change:+.1f}%', 939, 24, .52, _MINT)
    label = 'VMAF ERROR' if score_error else 'SAMPLED' if sampled else 'PAIRED'
    _text(bar, label, 1140, 24, .52, (111, 198, 255) if sampled else _MUTED, 1)

    peak = max((max(row) for row in history), default=0)
    top = next((s for s in (1, 2, 3, 4, 5, 8, 10, 15, 20, 30, 50, 80, 100) if s >= peak),
               float(np.ceil(peak)))
    for k, color in enumerate((_SKY, _MINT)):
        x = k*640
        cv2.line(bar, (x+17, 53), (x+17, 104), color, 3, cv2.LINE_AA)
        _text(bar, ('AV1', 'AV2')[k], x+29, 67, .86, color, 2)
        kind = 'KEY' if keys[-1][k] else 'INT'
        tint = (85, 189, 245) if keys[-1][k] else _MUTED
        _text(bar, f'{kind} {packet_bytes[k]/1000:.1f} kB', x+28, 87, .43, tint)
        if peak_packet_bytes is not None:
            _text(bar, f'MAX {peak_packet_bytes[k]/1000:.1f} kB', x+28, 106, .43, _INK)
        for offset, title, value in ((121, 'BITRATE Mb/s', mbps[k]),
                                     (224, '30F PEAK Mb/s', peak_30_mbps[k])):
            _text(bar, title, x+offset, 61, .46, _MUTED)
            number = '--' if value is None else format(value, '.3f' if value < 100 else '.2f')
            _text(bar, number, x+offset, 97, .86, _INK, 2)
        _text(bar, 'VMAF', x+327, 61, .46, _MUTED)
        _text(bar, '--' if vmaf[k] is None else f'{vmaf[k]:.2f}', x+327, 97, .86, _INK, 2)
        _trace(bar, history, keys, k, x+424, top, color)
    ok, jpg = cv2.imencode('.jpg', canvas, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise RuntimeError('Dual preview JPEG encoding failed')
    return jpg.tobytes()


def compact_panel(left, right, *, sensor_id, fps, mbps, vmaf, lag, keys, peak_30_mbps,
                  sampled=False, score_error=None, status='LIVE', profile=None, raw=False, **_):
    """One synchronized preview. Keep text outside the two uncropped 16:9 views."""
    canvas = np.empty((478, 1280, 3), np.uint8)
    header, footer = canvas[:38], canvas[398:]
    header[:] = (43, 31, 21)
    footer[:] = (34, 23, 16)
    cv2.circle(header, (21, 19), 5, _MINT if status == 'LIVE' else _SKY, -1, cv2.LINE_AA)
    _text(header, status, 37, 25, .56, _INK, 2)
    _text(header, f'J31   /   #{sensor_id}', 127, 25, .55, _INK)
    _text(header, '-- fps' if fps is None else f'{fps:.2f} fps', 385, 25, .55, _INK)
    if mbps[0] and mbps[1] is not None:
        delta = 100 * (mbps[1] / mbps[0] - 1)
        _text(header, f'AV2 rate   {delta:+.1f}%', 570, 25, .55, _MINT if delta < 0 else _INK)
    if score_error:
        score_state = 'VMAF unavailable'
    elif lag is None:
        score_state = 'VMAF warming up'
    else:
        mode = 'Sampled' if sampled else 'Paired'
        score_state = f'{mode} VMAF   /   lag {lag} frame' + ('' if lag == 1 else 's')
    _text(header, score_state, 921, 25, .52, _MUTED if not score_error else (108, 179, 255))

    for k, (picture, color) in enumerate(((left, _SKY), (right, _MINT))):
        x = 640*k
        _picture(canvas[38:398, x:x+640], picture)
        bar = footer[:, x:x+640]
        bar[:3] = color
        _text(bar, ('AV1', 'AV2')[k], 19, 40, .86, color, 2)
        label = 'dav1d' if k == 0 else _NAMES.get(profile, 'AVM')
        _text(bar, label, 19, 64, .48, _MUTED)
        for pos, title, value, places in ((132, 'RATE  Mb/s', mbps[k], 3),
                                          (305, 'VMAF', vmaf[k], 2),
                                          (474, 'PEAK  Mb/s', peak_30_mbps[k], 3)):
            _text(bar, title, pos, 27, .48, _MUTED)
            below = title == 'VMAF' and value is not None and value <= 90
            number = '--' if value is None else f'{value:.{places}f}'
            _text(bar, number, pos, 65, 1.01, (106, 184, 255) if below else _INK, 2)
        if keys[-1][k]:
            _text(bar, 'KEY', 84, 39, .43, (106, 184, 255))
    if raw:
        return canvas
    ok, encoded = cv2.imencode('.jpg', canvas, [cv2.IMWRITE_JPEG_QUALITY, 78])
    if not ok:
        raise RuntimeError('Paired JPEG encoding failed')
    return encoded.tobytes()
