"""Select the SCU200 camera ISP and VIO for the SU65 direct stream."""
from pathlib import Path
from shutil import copyfile

HERE = Path(__file__).resolve().parent


def stage(candidate_camera_path, output_camera_path):
    camera, out = Path(candidate_camera_path), Path(output_camera_path)
    rtl = out / "rtl"
    rtl.mkdir(parents=True, exist_ok=False)
    copyfile(camera / "camera-io.xdc", out / "camera-io.xdc")
    for name in ("add_stream.tcl", "elaborate.tcl"):
        copyfile(HERE / name, out / name)
    # The paired block-design Tcl used to enable CDC macros for the VIO.
    ip = (camera / "camera-ip.tcl").read_text()
    libraries = "XPM_LIBRARIES {XPM_FIFO XPM_MEMORY}"
    if ip.count(libraries) != 1:
        raise ValueError("Unexpected XPM library selection")
    (out / "camera-ip.tcl").write_text(
        ip.replace(libraries, "XPM_LIBRARIES {XPM_FIFO XPM_MEMORY XPM_CDC}"))
    for name in ("imx477_av1_source.sv", "rgb_yuyv.sv", "imx477_compact_demosaic.sv",
                 "imx477_pattern.sv"):
        copyfile(camera / "rtl" / name, rtl / name)
    # Discard the obsolete DMA top before adding sources to the project.
    video = (camera / "rtl/imx477_frame.v").read_text()
    video = video[video.index("module imx477_video("):]
    if "input wire test_pattern, sensor_on," not in video:
        raise ValueError("Expected the staged paired-fast camera ISP")
    (rtl / "imx477_video.v").write_text(video)
    for name in ("imx477_stream_camera.sv", "imx477_stream_ingress.sv"):
        copyfile(HERE / name, rtl / name)
