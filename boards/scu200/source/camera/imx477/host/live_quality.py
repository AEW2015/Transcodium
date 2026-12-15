"""Render matched encoder-input and decoded AV1 frames."""

import cv2
import numpy as np


def comparison_pixels(raw, encoded, *, planar_input=False, crop=None):
    """Convert matching visible BT.709 limited-range inputs for display only."""
    width, height = 640, 360
    size = (width, height)

    def to_bgr(y, cb, cr):
        if crop is not None:
            x, top = crop
            if (x % 2 or top % 2 or not 0 <= x <= 1920-width or not 0 <= top <= 1080-height):
                raise ValueError("The 640 by 360 I420 crop needs an even origin inside the frame")
            y = y[top:top+height, x:x+width]
            region = np.s_[top//2:(top+height)//2, x//2:(x+width)//2]
            cb, cr = cb[region], cr[region]
        y = (cv2.resize(y, size, interpolation=cv2.INTER_AREA).astype(np.int32) - 16) * 298
        cb = cv2.resize(cb, size, interpolation=cv2.INTER_AREA).astype(np.int32) - 128
        cr = cv2.resize(cr, size, interpolation=cv2.INTER_AREA).astype(np.int32) - 128
        return np.clip((np.stack((y + 541 * cb, y - 55 * cb - 136 * cr,
                                   y + 459 * cr), axis=-1) + 128) >> 8, 0, 255).astype(np.uint8)

    def planar_to_bgr(picture):
        yuv = np.frombuffer(picture, dtype=np.uint8)
        luma_end = 1920 * 1080
        cb_end = luma_end + luma_end // 4
        return to_bgr(yuv[:luma_end].reshape(1080, 1920),
                      yuv[luma_end:cb_end].reshape(540, 960),
                      yuv[cb_end:].reshape(540, 960))

    if planar_input:
        left = planar_to_bgr(raw)
    else:
        yuyv = np.frombuffer(raw, dtype=np.uint8).reshape(1080, 1920, 2)
        left = to_bgr(yuyv[:, :, 0], yuyv[:, ::2, 1], yuyv[:, 1::2, 1])
    return left, planar_to_bgr(encoded)


def comparison_canvas(raw, encoded, rates, vmaf=None, measuring=False, *,
                      planar_input=False, capture_header=None):
    left, right = comparison_pixels(raw, encoded, planar_input=planar_input)
    height, width = left.shape[:2]
    labels = ("Encoder input I420", "Decoded FPGA AV1") if planar_input else ("Raw YUYV", "Decoded AV1")
    header_height = 56 if capture_header else 30
    canvas = np.zeros((height + header_height, width * 2 + 4, 3), dtype=np.uint8)
    canvas[header_height:, :width] = left
    canvas[header_height:, width + 4:] = right
    if capture_header:
        cv2.putText(canvas, capture_header, (10, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.52,
                    (235, 235, 235), 1, cv2.LINE_AA)
    if rates is not None:
        raw_rate = rates.get("raw_mb_s", rates["pcie_mb_s"])
        labels = (f"{labels[0]} | {raw_rate:.1f} MB/s",
                  f"{labels[1]} | {rates['av1_mbps'] / 8:.3f} MB/s")
    if measuring:
        score = "VMAF warming up" if vmaf is None else f"VMAF {vmaf:.1f} (rolling)"
        labels = (labels[0], f"{labels[1]} | {score}")
    for x, label in ((10, labels[0]), (width + 14, labels[1])):
        cv2.putText(canvas, label, (x, header_height - 9), cv2.FONT_HERSHEY_SIMPLEX, 0.55,
                    (235, 235, 235), 1, cv2.LINE_AA)
    return canvas


def comparison_jpeg(raw, encoded, rates, vmaf=None, measuring=False, *, planar_input=False):
    canvas = comparison_canvas(raw, encoded, rates, vmaf, measuring, planar_input=planar_input)
    ok, jpeg = cv2.imencode(".jpg", canvas)
    if not ok:
        raise RuntimeError("Could not encode comparison preview")
    return jpeg.tobytes()
