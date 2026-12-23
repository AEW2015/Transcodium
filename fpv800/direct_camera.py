"""Checked CrossLinkU V4L2 source. Return only complete 1080p I420 frames."""
import sys
from pathlib import Path
q=Path.home()/'Transcodium-Lattice-AV1-AV2/loadouts/lattice-av1-av2/bench/certuspro/pcie_av1/build/av1-prototypes/quad'
original_path = sys.path.copy()
sys.path[:0]=[str(q/'pilot'),str(q/'ladder/round7/transport'),str(q/'ladder/round7/host'),str(q/'ladder/round7/bench')]
import direct
sys.path[:] = original_path

def camera(device='/dev/video0',stop_event=None):
    actual=Path('/dev/v4l/by-id/usb-Lattice_Semiconductor_Lattice_USB23_00000001-video-index0')
    if not actual.is_char_device() or actual.resolve()!=Path(device).resolve():raise RuntimeError('CrossLinkU device changed')
    return direct.Reader(str(actual.resolve()),stop_event)
