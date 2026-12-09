"""Use the shared full-picture PCM transport wrapper with the HEVC encoder."""

from pathlib import Path
import sys

source = Path(__file__).resolve().parents[1] / "rtl/prores/prores_avc_full_pcm_axi.sv"
wrapper = source.read_text()
for avc, hevc in (
    ("prores_avc_full_pcm_axi", "prores_hevc_full_pcm_axi"),
    ("avc_pcm_full_encode", "hevc_pcm_full_encode"),
):
    if wrapper.count(avc) != 1:
        raise SystemExit(f"Expected one {avc} in {source.name}")
    wrapper = wrapper.replace(avc, hevc)
Path(sys.argv[1]).write_text(wrapper)
