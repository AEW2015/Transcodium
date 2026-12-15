"""Add the J31 camera and cam6 diagnostic transport to the SU45P encoder."""
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
SU45 = HERE.parent
PORTS = SU45.parent
CAMERA = PORTS.parent
SOURCE = CAMERA.parents[1]
sys.path.insert(0, str(SU45))

from stage import stage


def transport(root, out):
    # Specialize the same two-slot PCIe queue and CDC as the G30 profile.
    # The temporary block design is used only as an input to the transform.
    common = root / "rtl/common"
    common.mkdir(parents=True)
    (root / "vivado").mkdir()
    files = ("codec_clock_bridge.sv", "pcie_queued_codec_transport.sv")
    for name in (*files, "av1_paired_source_output.sv"):
        shutil.copyfile(SOURCE / "rtl/common" / name, common / name)
    for name in ("full_shell.tcl", "lpddr_interface.tcl"):
        shutil.copyfile(SOURCE / "vivado" / name, root / "vivado" / name)
    for script in ("transport/apply.py", "fastdma/apply.py"):
        subprocess.run([sys.executable, "-B", PORTS / "su65" / script, root], check=True)
    subprocess.run([sys.executable, "-B", PORTS / "su65/realtime.py",
                    "--prefetch-only", root], check=True)
    for name in files:
        file = common / name
        rtl = file.read_text().replace("FREQ_HZ 250000000", "FREQ_HZ 125000000")
        rtl = rtl.replace("FREQ_HZ 200000000", "FREQ_HZ 187500000")
        if file.name == "pcie_queued_codec_transport.sv":
            if rtl.count("32'h336d6163") != 1:
                raise ValueError("Expected one cam3 command")
            rtl = rtl.replace("32'h336d6163", "32'h366d6163").replace("CAM3_REQUEST", "CAM6_REQUEST")
        (out / file.name).write_text(rtl)


def prepare(out):
    platform = out / "platform"
    platform.mkdir()
    with TemporaryDirectory(dir=out) as temp:
        tmp = Path(temp)
        core = tmp / "core"
        stage(core)
        for name in ("rtl", "camera/rtl", "host"):
            target = out / name
            target.parent.mkdir(exist_ok=True)
            (core / name).rename(target)
        transport(tmp, platform)

    shutil.copyfile(SOURCE / "vivado/codec_clock_bridge.xdc", platform / "codec_clock_bridge.xdc")
    for name in ("queued_codec_bar.sv", "queued_codec_cq_cc.sv"):
        shutil.copyfile(SOURCE / "rtl/common" / name, platform / name)
    for name in ("stream_pair.sv", "stream_platform.sv", "stream_clocks.sv",
                 "pcie.xdc", "imx477_av1_frontend.sv"):
        shutil.copyfile(HERE / name, platform / name)
    request = (CAMERA / "rtl/imx477_av1_request.sv").read_text()
    if request.count("FIFO_WRITE_DEPTH(4096)") != 1:
        raise ValueError("Unexpected camera FIFO")
    (platform / "imx477_av1_request.sv").write_text(
        request.replace("FIFO_WRITE_DEPTH(4096)", "FIFO_WRITE_DEPTH(1024)"))
    for name in ("add_stream.tcl", "elaborate.tcl"):
        shutil.copyfile(PORTS / "su65/stream/camera" / name, out / "camera" / name)
    shutil.copyfile(CAMERA / "camera-io.xdc", out / "camera/camera-io.xdc")
    shutil.copyfile(HERE / "camera-ip.tcl", out / "camera/camera-ip.tcl")
    for name in ("ip.tcl", "route.tcl", "profile.txt", "combined.txt"):
        shutil.copyfile(HERE / name, out / name)
    for name in ("inter-min-ac.txt", "refresh-bytes.txt"):
        shutil.copyfile(SU45 / ("base-" + name), out / name)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve())
