"""Live-only and recording views for the SCU200 notebooks."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from importlib import reload
from pathlib import Path
from queue import Queue, Empty, Full
import time

from IPython.display import Image, display


def watch(frames=500, *, save_raw=False, required_format=None, identify_profile=False):
    """Publish every paired image on the notebook cell's own execution thread."""
    import paired_monitor_view
    import paired_monitor
    import live_cam3

    # Refresh helpers when rerunning the notebook in the same kernel.
    reload(paired_monitor_view)
    reload(live_cam3)
    reload(paired_monitor)
    devices = sorted(Path('/dev').glob('scu200-codec-*'))
    if len(devices) != 1:
        raise RuntimeError(f"Expected one SCU200 codec device. Found {devices}")
    if required_format is not None:
        actual = live_cam3.camera_format(devices[0])
        if actual != required_format:
            raise RuntimeError(f"Required {required_format}, device reports {actual!r}")
    project = Path(__file__).resolve().parents[1]
    output = project / 'build/paired-live' / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    pending = Queue(maxsize=8)
    shown = []
    handle = None

    def enqueue(jpg, stats):
        # This queue holds only preview JPEGs. A blocked front end must
        # never interrupt acquisition or remove pairs from the VMAF pass.
        try:
            pending.put_nowait((jpg, stats))
        except Full:
            try:
                pending.get_nowait()
            except Empty:
                pass
            pending.put_nowait((jpg, stats))

    print(f"Starting {frames} live pairs. Watch the green bar below.", flush=True)
    profile = None
    if identify_profile:
        if required_format != 'cam6':
            raise ValueError('Profile detection requires cam6')
        from cam6 import CameraProfile
        profile = CameraProfile()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix='camera') as worker:
        task = worker.submit(paired_monitor.capture_live, devices[0], output, enqueue,
                             frames=frames, save_raw=save_raw, required_format=required_format, cam6_profile=profile)
        while not task.done() or not pending.empty():
            try:
                jpg, stats = pending.get(timeout=.04)
            except Empty:
                continue
            image = Image(data=jpg, format='jpeg', width=960)
            # Set the first output to the same MIME type as all replacements.
            if handle is None:
                handle = display(image, display_id=True)
            else:
                handle.update(image)
            shown.append(time.monotonic())
            if stats['frames'] == frames:
                (output / 'last-pair.jpg').write_bytes(jpg)
        summary, rows = task.result()

    if identify_profile:
        profile.save(output)
    rate = (len(shown)-1)/(shown[-1]-shown[0]) if len(shown) > 1 else 0
    print(f"Finished  ·  {len(shown)} of {frames} previews sent at {rate:.2f}/s"
          f"  ·  {summary['gaps']} missing sensor IDs")
    print(f"Sensor {summary['fps']:.3f} fps  ·  I420 {summary['raw_mbps']:.2f} Mb/s"
          f"  ·  AV1 {summary['av1_mbps']:.2f} Mb/s  ·  Mean VMAF {summary['mean_vmaf']:.2f}")
    print("Press Ctrl+Enter in this cell to watch another live run.")
    return output, summary, rows
