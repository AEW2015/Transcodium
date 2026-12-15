"""Render an AVM-decoded 1080p I420 picture and independent live metrics."""
import cv2
import numpy as np


_WIDTH, _HEIGHT, _BAR = 960, 540, 84
_FONT = cv2.FONT_HERSHEY_SIMPLEX
_INK = (249, 247, 238)
_MUTED = (200, 180, 160)
_MINT = (185, 232, 107)
_SKY = (249, 204, 135)
# BT.709 limited-range Y, Cb, Cr to BGR. Apply offsets in the same pass.
_MATRIX = np.array([[1.164383, 2.112402, 0],
                    [1.164383, -0.213249, -0.532909],
                    [1.164383, 0, 1.792741]], dtype=np.float32)
_CONVERT = np.column_stack((_MATRIX, -_MATRIX @ np.array([16, 128, 128], np.float32)))


def _text(canvas, text, x, y, size, color, weight=1):
    cv2.putText(canvas, text, (x, y), _FONT, size, color, weight, cv2.LINE_AA)


def _template():
    bar = np.empty((_BAR, _WIDTH, 3), np.uint8)
    bar[:] = (34, 24, 17)
    for x, title in ((165, 'AV2 BITRATE'), (373, 'VMAF'), (533, 'SENSOR'), (748, 'SCORE LAG')):
        cv2.line(bar, (x-20, 17), (x-20, 66), (69, 56, 44))
        _text(bar, title, x, 26, .47, _MUTED)
    return bar


_TEMPLATE = _template()


def panel(decoded, *, sensor_id, fps, mbps, vmaf, lag, status='LIVE'):
    """Return a JPEG with a 960x540 picture and a separate metric strip."""
    count = _WIDTH * _HEIGHT
    raw = np.frombuffer(decoded, np.uint8)
    if raw.size != 6*count:
        raise ValueError('Expected 1920x1080 visible I420')
    canvas = np.empty((_BAR + _HEIGHT, _WIDTH, 3), np.uint8)
    # Average each 2x2 luma group. Chroma is already at the target size.
    y = cv2.resize(raw[:4*count].reshape(1080, 1920), (_WIDTH, _HEIGHT),
                   interpolation=cv2.INTER_AREA)
    u, v = raw[4*count:].reshape(2, _HEIGHT, _WIDTH)
    cv2.transform(cv2.merge((y, u, v)), _CONVERT, dst=canvas[_BAR:])

    bar = canvas[:_BAR]
    bar[:] = _TEMPLATE
    color = _MINT if status == 'LIVE' else _SKY
    cv2.circle(bar, (26, 24), 5, color, -1, cv2.LINE_AA)
    _text(bar, status, 40, 30, .59, color, 2)
    frame = f'Frame {sensor_id}'
    _text(bar, frame, 20, 60, min(.52, 116/cv2.getTextSize(frame, _FONT, 1, 1)[0][0]), _INK)

    def metric(x, width, value, fmt, suffix='', ink=_INK):
        text = '--' if value is None else format(value, fmt)
        space = width - (cv2.getTextSize(suffix, _FONT, .55, 1)[0][0]+10 if suffix else 0)
        size = min(.96, (space-2)/cv2.getTextSize(text, _FONT, 1, 2)[0][0])
        _text(bar, text, x, 63, size, ink, 2)
        if suffix:
            end = x + cv2.getTextSize(text, _FONT, size, 2)[0][0]
            _text(bar, suffix, end+8, 62, .55, _MUTED)

    metric(165, 172, mbps, '.3f', 'Mb/s')
    metric(373, 124, vmaf, '.2f', ink=_MINT if vmaf is not None else _MUTED)
    metric(533, 179, fps, '.3f', 'fps')
    metric(748, 190, lag, 'd', 'frame' if lag == 1 else 'frames')
    ok, image = cv2.imencode('.jpg', canvas, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise RuntimeError('JPEG encoding failed')
    return image.tobytes()
