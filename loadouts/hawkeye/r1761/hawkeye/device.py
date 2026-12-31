"""Local Linux transport. Reading status never opens the character device."""
from dataclasses import dataclass
from pathlib import Path
import ctypes
import errno
import fcntl
import os
import stat
import struct
import time

from . import _identity as identity
from .errors import Busy, HawkEyeError, require


DEVICE = Path("/dev/hawkeye0")
PCI = Path("/sys/bus/pci/devices")
MODULE = Path("/sys/module/hawkeye")
MISC = Path("/sys/class/misc/hawkeye0")
ROOT = "0000:00:01.1"
BDF = "0000:02:00.0"
INFO = struct.Struct("=10I64s64s")
BUFFER = struct.Struct("=QQIIII")
GET_INFO = (2 << 30) | INFO.size << 16 | 0x4d60
QUEUE = (1 << 30) | BUFFER.size << 16 | 0x4d61
TAKE = (3 << 30) | BUFFER.size << 16 | 0x4d62
PARK = 0x4d65
CANCEL = 0x4d66
MAX_INPUT = 0x200000
MAX_OUTPUT = 0x80000 - 32
SLOTS = 6


@dataclass(frozen=True)
class Status:
    state: str
    message: str
    address: str = BDF
    link: str = ""
    firmware: str = ""
    boot_ms: int = 0
    completed: int = 0
    remaining: int = 0
    opens: int = 0
    expires: int = 0

    @property
    def ready(self):
        return self.state == "ready"

    def check(self, frames=0):
        if self.state == "busy":
            raise Busy()
        require(self.ready, self.state, self.message)
        require(0 <= frames <= self.remaining, "capacity",
                f"This job needs {frames:,} frames. This test has {self.remaining:,} remaining.")
        if frames:
            # Admission estimate at 10 fps plus one minute for teardown.
            require(self.expires - time.time() >= 60 + frames / 10, "window",
                    "Too little time remains for this job. Choose a shorter clip or contact the operator.")
        return self


def _read(path):
    return path.read_text(encoding="ascii").strip()


def _config(dev, expected):
    cached = tuple(int(_read(dev/k), 16) for k in ("vendor", "device"))
    with (dev/"config").open("rb", buffering=0) as f:
        vendor, device, command = struct.unpack("<HHH", f.read(6))
    require((vendor, device) == cached and vendor != 0xffff, "stale",
            "The PCIe link is unavailable. Stop here and contact the bench operator.")
    require(cached == expected, "wrong_device", "This slot has a different device. Contact the operator.")
    return command


def _state(words, command, now):
    if words == "state=quarantined":
        return Status("quarantined", "Hardware stopped after a fault. Contact the operator before retrying.")
    fields = dict(word.split("=",1) for word in words.split())
    require(len(fields) == len(words.split()) and fields["abi"] == "1", "incompatible",
            "Unexpected driver status. Ask the operator to check the beta installation.")
    require(fields["image"] == identity.BASE_ID and fields["sof"] == identity.SOF_SHA256 and
            fields["token"] == identity.BASE_ID[:16], "incompatible",
            "Firmware and driver do not match this beta. Contact the operator.")
    boot,flags,owned,drain,head,arm = (int(fields[k],16) for k in
                                      ("boot","flags","occupied","drain","head","arm"))
    sent,done,opens,limit,expires = (int(fields[k]) for k in
                                      ("accepted","completed","opens","limit","expires"))
    require(boot & 0xffff == 0x08fb and 430 <= boot >> 16 <= 9005 and 0 <= done <= sent <= limit <= 108000,
            "startup_failed", "Card startup or its frame counters failed a check. Contact the operator.")
    details = dict(link="Gen3 x1", firmware=fields["token"], boot_ms=boot >> 16,
                   completed=done, remaining=limit-sent, opens=opens, expires=expires)
    if flags & ~3 or drain & ~31 or arm & 8:
        return Status("fault", "The card reported an error. Stop and contact the operator.", **details)
    if fields["state"] == "busy":
        return Status("busy", str(Busy()), **details)
    first = fields["state"] == "ready" and arm == 0x41524d01 and drain & 1 and not sent and not opens
    parked = fields["state"] == "idle" and arm == 0x41524d56 and drain == 30 and opens > 0
    require(command & 7 == 2 and (first or parked) and sent == done and not (flags or owned or head),
            "unsafe", "The card has not returned to a known idle state. Contact the operator.")
    if expires <= now or sent >= limit:
        return Status("expired", "This test window has ended. Contact the operator for a new session.", **details)
    return Status("ready", "Ready to encode.", **details)


def _node():
    major,minor = map(int, _read(MISC/"dev").split(":"))
    return os.makedev(major,minor)


def status():
    """Check live link, driver build, authorization and idle state. Never attempts recovery."""
    try:
        if not (PCI/BDF).exists():
            return Status("absent", "HawkEye was not found. Run on the Linux host with the card.")
        dev = (PCI/BDF).resolve(strict=True)
        root = (PCI/ROOT).resolve(strict=True)
        require(dev.parent == root and {p.name for p in root.iterdir() if p.name.startswith("0000:")
                and len(p.name)==len(BDF)} == {BDF}, "topology", "Unexpected PCIe slot layout. Contact the operator.")
        _config(root, (0x8086,0x1905))
        command = _config(dev, (0x1172,0xa149))
        require(all(_read(dev/(prefix+"_link_width"))=="1" and
                    _read(dev/(prefix+"_link_speed"))=="8.0 GT/s PCIe" for prefix in ("current","max")),
                "link", "HawkEye requires its full Gen3 x1 link. Contact the operator.")
        start,end,flags = (int(v,16) for v in _read(dev/"resource").splitlines()[0].split())
        # Farm is x86-64 with an identity mapping for this 32-bit BAR.
        # The cached sysfs resource can survive a reset of the live BAR.
        with (dev/"config").open("rb", buffering=0) as config:
            config.seek(16)
            live_bar = config.read(4)
        require(start and not start & 4095 and end-start == 4095 and flags & 512 and
                len(live_bar) == 4 and int.from_bytes(live_bar, "little") == start and
                (dev/"resource0").stat().st_size == 4096,
                "bar", "The live PCIe BAR does not match the host allocation. Stop and contact the operator.")
        require((dev/"driver").is_symlink() and (dev/"driver/module").resolve() == MODULE,
                "driver", "The HawkEye beta driver is not running. Ask the operator to check the host.")
        require(identity.BUILD_ID and os.uname().release == identity.KERNEL and
                (MODULE/"notes/.note.gnu.build-id").read_bytes() ==
                struct.pack("=3I4s",4,20,3,b"GNU\0")+bytes.fromhex(identity.BUILD_ID),
                "incompatible", "This client does not match the installed driver. Use the paired beta package.")
        status = _state(_read(MODULE/"parameters/status"), command, time.time())
        if status.ready:
            node = DEVICE.lstat()
            require(stat.S_ISCHR(node.st_mode) and node.st_rdev == _node(), "driver", "Unexpected device node.")
            require(os.access(DEVICE, os.R_OK|os.W_OK), "permission",
                    "Ask the operator for HawkEye device access, then sign in again.")
        return status
    except HawkEyeError as exc:
        return Status(exc.code, str(exc))
    except PermissionError:
        return Status("permission", "HawkEye status is inaccessible. Contact the operator.")
    except (OSError, ValueError, KeyError, IndexError, struct.error):
        return Status("unavailable", "Could not verify the card. Share the status report with the operator.")


def _device_error(exc):
    if exc.errno == errno.EBUSY:
        return Busy()
    if exc.errno in (errno.EPERM, errno.EACCES):
        return HawkEyeError("permission", "Device access or the authorized time window is unavailable.")
    if exc.errno == errno.ENOSPC:
        return HawkEyeError("capacity", "The test frame limit was reached.")
    return HawkEyeError("device", f"Card operation failed ({exc.strerror}). Check status before retrying.")


def _cleanup_error(detail, close_error=None):
    if close_error is not None:
        close_detail = str(close_error) or type(close_error).__name__
        detail = f"{detail} Closing the device descriptor also failed ({close_detail})."
    return HawkEyeError("cleanup", f"Could not verify cleanup. {detail} Stop and contact the operator.")


class Stream:
    """One exclusive file descriptor. No dispatcher, background daemon or network calls."""
    def __init__(self, frames):
        self.frames = frames
        self.fd = None
        self.output = ctypes.create_string_buffer(MAX_OUTPUT)

    def __enter__(self):
        state = status().check(self.frames)
        try:
            expected = _node()
            self.fd = os.open(DEVICE, os.O_CLOEXEC|os.O_RDWR|os.O_NONBLOCK|os.O_NOFOLLOW)
            node = os.fstat(self.fd)
            require(stat.S_ISCHR(node.st_mode) and node.st_rdev == expected, "device", "Device node changed.")
            self.first = self.info()
            require(self.first+self.frames <= state.completed+state.remaining, "capacity", "Frame limit changed.")
            return self
        except BaseException as exc:
            if self.fd is not None:
                # The driver may already own the stream. Do not issue ioctls
                # if we cannot verify the opened node or its initial ledger.
                self._fail_cleanup(exc)
            if isinstance(exc, OSError):
                raise _device_error(exc) from exc
            raise

    def _fail_cleanup(self, error):
        detail = str(error) or type(error).__name__
        try:
            self._close()
        except (OSError, KeyboardInterrupt) as close_error:
            raise _cleanup_error(detail, close_error) from error
        raise _cleanup_error(detail) from error

    def _close(self):
        if self.fd is not None:
            fd,self.fd = self.fd,None
            os.close(fd)

    def __exit__(self, typ, exc, tb):
        try:
            if typ is None:
                self.wait_idle()
                fcntl.ioctl(self.fd, PARK)
                require(self.info() == self.first + self.frames, "ledger",
                        "Frame accounting changed at close.")
            else:
                fcntl.ioctl(self.fd, CANCEL)
                retired = self.info()
                require(self.first <= retired <= self.first + self.frames, "ledger",
                        "Unexpected completion count during cancellation.")
        except BaseException as error:
            # A lost acknowledgment is ambiguous. Never replay a transition.
            # The kernel release path still drains or quarantines the device.
            self._fail_cleanup(error)
        try:
            self._close()
        except (OSError, KeyboardInterrupt) as error:
            detail = str(error) or type(error).__name__
            raise _cleanup_error(f"Closing the device descriptor failed ({detail}).") from error
        return False

    def wait_idle(self):
        deadline = time.monotonic() + 3
        while self.info(draining=True) is None:
            require(time.monotonic() < deadline, "timeout", "The card did not drain in time.")
            time.sleep(0.0001)

    def info(self, draining=False):
        data = bytearray(INFO.size)
        fcntl.ioctl(self.fd, GET_INFO, data)
        v = INFO.unpack(data)
        require(v[:6]==(65536,SLOTS,MAX_INPUT,MAX_OUTPUT,1,101) and v[6]==v[7] and
                v[8] == 0 and not v[9] & ~30 and v[10:]==(identity.BASE_ID.encode(),identity.SOF_SHA256.encode()),
                "ledger","Card identity or frame accounting changed. Stop and contact the operator.")
        if draining:
            require(v[6] == self.first + self.frames, "ledger", "Incorrect number of completions.")
            if v[9] != 30:
                return None
        require(v[9] == 30, "ledger", "Expected an idle stream.")
        return v[6]

    def queue(self, sequence, data):
        payload = ctypes.create_string_buffer(data, len(data))
        fcntl.ioctl(self.fd,QUEUE,BUFFER.pack(ctypes.addressof(payload),0,sequence,len(data),0,0))

    def take(self, sequence):
        address=ctypes.addressof(self.output)
        buf=bytearray(BUFFER.pack(address,0,sequence,MAX_OUTPUT,0,0))
        fcntl.ioctl(self.fd,TAKE,buf)
        pointer,elapsed,index,size,cookie,reserved=BUFFER.unpack(buf)
        require(pointer==address and index==sequence and 0<size<=MAX_OUTPUT and cookie==sequence+1 and
                not reserved,"ledger","Invalid driver completion. Stop and contact the operator.")
        return ctypes.string_at(address, size), elapsed
