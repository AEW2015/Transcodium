"""HawkEye local PCIe video encoder."""
from .clips import Clip, check, sample
from .device import Status, status
from .errors import Busy, Cancelled, HawkEyeError
from .jobs import Result, encode, load
from .progress import Progress

__version__ = "0.1.0b2"
__all__ = ["Busy", "Cancelled", "Clip", "HawkEyeError", "Progress", "Result", "Status",
           "check", "encode", "load", "paired", "sample", "status"]


def paired():
    """Return True if this package contains a specific driver and firmware identity."""
    from . import _identity
    return bool(_identity.BUILD_ID and _identity.KERNEL and _identity.BASE_ID and _identity.SOF_SHA256)
