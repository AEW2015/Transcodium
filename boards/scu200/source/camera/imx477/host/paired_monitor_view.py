"""Paired I420 and dav1d display. Rates and scores are supplied before scaling."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import cv2
import numpy as np
from live_cam3 import FRAME_BYTES, YUV420_BYTES, visible_i420
from live_quality import comparison_pixels
from paired_timeline import timeline  # Also used by the recording notebook.

INK = (39, 30, 19)
WHITE = (250, 249, 243)
MUTED = (200, 182, 157)
MINT = (188, 225, 74)
BLUE = (251, 194, 111)
AMBER = (76, 184, 255)


def panel(raw, decoded, stats, count, *, mode="REPLAY", crop=None, history=None):
    left, right = comparison_pixels(raw, decoded, planar_input=True, crop=crop)
    canvas = np.full((628 if history else 508,1284,3), INK, dtype=np.uint8)
    canvas[92:452, :640] = left
    canvas[92:452, 644:] = right

    def label(text, x, y, scale=.58, color=WHITE, weight=1, align_right=False):
        if align_right:
            x -= cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, weight)[0][0]
        cv2.putText(canvas, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX,
                    scale, color, weight, cv2.LINE_AA)

    def number(key, digits=2):
        return f"{stats[key]:.{digits}f}" if stats[key] is not None else "..."

    color = MINT if mode == "LIVE" else BLUE
    cv2.circle(canvas, (21,24), 6, color, -1, cv2.LINE_AA)
    label(mode, 39,31,.58,color,2)
    label("SCU200   /   IMX477    +    AV1", 143,31,.56)
    label(f"Pair {stats['frames']} of {count}   /   Sensor ID {stats['frame_id']}", 472,31,.56,MUTED)
    rate = f"Sensor {number('fps',3)} fps" if stats['fps'] else "First sample"
    if 'sent_fps' in stats:
        rate += f"    Sent {number('sent_fps',1)}/s"
    label(rate,1263,31,.56,WHITE,2,True)
    cv2.line(canvas,(19,47),(1265,47),(76,62,46),3)
    if mode in ("LIVE", "SAVED"):
        cv2.line(canvas,(19,47),(19+round(1246*stats['frames']/count),47),color,3)
    for x, name, rate, color in [(0,"Encoder input   /   I420","raw_mbps",BLUE),
                                  (644,"Decoded FPGA AV1","av1_mbps",MINT)]:
        label(name, x+20,77,.65,WHITE,2)
        payload = stats['raw_bytes' if x == 0 else 'av1_bytes']
        label(f"{number(rate)} Mb/s" if stats[rate] is not None else f"{payload:,} bytes",
              x+619,77,.66,color,2,True)
    label("Frame VMAF",20,487,.57,MUTED)
    label(number('frame_vmaf'),165,488,.76,MINT if stats['frame_vmaf'] > 90 else AMBER,2)
    label(f"Last {min(30,stats['frames'])} frames" if stats['frames']>1 else "First frame",308,487,.57,MUTED)
    label(number('mean_vmaf'),481,488,.76,MINT if stats['mean_vmaf'] > 90 else AMBER,2)
    label("Goal > 90",606,487,.57,MUTED)
    label(f"ID gaps   {stats['gaps']}",845,487,.57,AMBER if stats['gaps'] else MUTED)
    label("640 x 360 crop" if crop else "1920 x 1080",1263,487,.57,MUTED,1,True)
    if history:
        # Send the two traces in the same display update as the video.
        # Stop at the presented frame even if scoring has run ahead.
        times, rates, scores = np.asarray(history, dtype=float).T
        span = max(times[-1], (count-1)/30) if len(history) < count else times[-1]
        xs = times * (557 / span)
        for offset, title, values, color, start in [
            (0, 'AV1 payload   Mb/s', rates, BLUE, 1),
            (644, 'Frame VMAF', scores, MINT, 0),
        ]:
            label(title, offset+20, 526, .58, color, 2)
            label(f'{times[-1]:.2f} s', offset+618, 526, .52, MUTED, 1, True)
            if len(values) <= start:
                continue
            data = values[start:]
            if start:
                low, high = max(0, np.floor(data.min()-.1)), np.ceil(data.max()+.1)
            else:
                low, high = min(90, np.floor(data.min())), max(100, np.ceil(data.max()))
            x = offset+62
            for limit, y in [(high, 543), (low, 609)]:
                label(f'{limit:g}', x-9, y+6, .51, MUTED, 1, True)
                cv2.line(canvas, (x,y), (x+557,y), (83,64,48))
            ys = 609 - (data-low)*66/(high-low)
            points = np.rint(np.column_stack((xs[start:]+x,ys))).astype(np.int32)
            cv2.polylines(canvas, [points], False, color, 2, cv2.LINE_AA)
            cv2.circle(canvas, tuple(points[-1]), 4, color, -1, cv2.LINE_AA)
    return canvas


def jpeg(canvas, *, preview=False):
    # Scale only the live notebook refresh. Send the final still at full size.
    if preview:
        height = round(canvas.shape[0] * 960 / canvas.shape[1])
        canvas = cv2.resize(canvas, (960,height), interpolation=cv2.INTER_AREA)
    ok, image = cv2.imencode('.jpg', canvas, [cv2.IMWRITE_JPEG_QUALITY, 75 if preview else 92])
    if not ok:
        raise RuntimeError("Preview JPEG failed")
    return image.tobytes()


def ffmpeg_path():
    ffmpeg = os.environ.get('SCU200_CAMERA_FFMPEG') or str(Path(sys.executable).with_name('ffmpeg'))
    if not Path(ffmpeg).exists():
        ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise FileNotFoundError('Use the SCU200 camera kernel with FFmpeg')
    return ffmpeg


def detail(directory, sample, stats, count, crop):
    """Decode through this pair, then render matching native-pixel regions as PNG."""
    root = Path(directory)
    meta = json.loads((root/'manifest.json').read_text())
    frame = meta['frames'][sample.index]
    if (frame['frame_id'], frame['capture_timestamp']) != (sample.sensor_id, sample.tick):
        raise ValueError('Selected frame does not match the recorded sensor ID')
    with (root/meta['reference_path']).open('rb') as f:
        f.seek(frame['reference_offset'])
        raw = visible_i420(f.read(FRAME_BYTES))
    command = [ffmpeg_path(), '-nostdin', '-v', 'error', '-xerror', '-c:v', 'libdav1d',
               '-i', root/meta['av1_path'], '-vf', f'trim=start_frame={sample.index},crop=1920:1080:0:0',
               '-frames:v','1','-pix_fmt','yuv420p','-f','rawvideo','pipe:1']
    decoded = subprocess.check_output(command)
    if len(decoded) != YUV420_BYTES or len(raw) != YUV420_BYTES:
        raise RuntimeError('Incomplete detail frame')
    image = panel(raw, decoded, stats, count, mode="DETAIL", crop=crop)
    ok, data = cv2.imencode('.png', image)
    if not ok:
        raise RuntimeError('Preview PNG failed')
    return data.tobytes()


def export_replay(directory, rows, metrics):
    """Replay all pairs with original live scores, including frames between screen updates."""
    root = Path(directory)
    manifest = json.loads((root/'manifest.json').read_text())
    if not manifest['reference_path'] or len(rows) != len(manifest['frames']):
        raise ValueError('Replay requires a full recording with save_raw=True')
    target = root/'comparison.mp4'
    base = [ffmpeg_path(), '-nostdin', '-v','error','-xerror']
    decode = base+['-c:v','libdav1d','-threads','3','-i',root/manifest['av1_path'],
                   '-vf','crop=1920:1080:0:0','-fps_mode','passthrough','-pix_fmt','yuv420p',
                   '-f','rawvideo','pipe:1']
    encode = base+['-f','rawvideo','-pix_fmt','bgr24','-s','1284x508','-framerate',
                   f"{manifest['measured_capture_fps']:.8f}",'-i','pipe:0','-c:v','libx264',
                   '-crf','16','-preset','veryfast','-threads','4','-pix_fmt','yuv420p',
                   '-movflags','+faststart','-y',root/'comparison.tmp.mp4']
    running = []
    with ExitStack() as stack:
        source = stack.enter_context((root/manifest['reference_path']).open('rb'))
        log = stack.enter_context((root/'replay.log').open('wb'))
        reader = stack.enter_context(subprocess.Popen(decode, stdout=subprocess.PIPE, stderr=log))
        try:
            writer = stack.enter_context(subprocess.Popen(encode, stdin=subprocess.PIPE, stderr=log))
            try:
                for sample, entry in zip(rows, manifest['frames'], strict=True):
                    if (entry['frame_id'],entry['capture_timestamp'],entry['av1_packet_bytes']) != (
                            sample.sensor_id,sample.tick,sample.av1_bytes):
                        raise ValueError('Replay metrics do not match the native stream')
                    raw, decoded = source.read(FRAME_BYTES), reader.stdout.read(YUV420_BYTES)
                    if len(raw) != FRAME_BYTES or len(decoded) != YUV420_BYTES:
                        raise RuntimeError('Short recording')
                    running.append(sample)
                    image = panel(visible_i420(raw), decoded, metrics(running), len(rows))
                    writer.stdin.write(image.tobytes())
                writer.stdin.close()
                if source.read(1) or reader.stdout.read(1) or reader.wait(timeout=15) or writer.wait(timeout=30):
                    raise RuntimeError('Replay failed. See replay.log')
            finally:
                if writer.poll() is None:
                    writer.kill()
        finally:
            if reader.poll() is None:
                reader.kill()
    (root/'comparison.tmp.mp4').replace(target)
    return target
