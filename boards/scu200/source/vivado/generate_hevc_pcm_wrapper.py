"""Use the shared full-picture PCM transport wrapper with the HEVC encoder."""

from pathlib import Path
import sys

source = Path(__file__).resolve().parents[1] / "rtl/prores/prores_avc_full_pcm_axi.sv"
wrapper = source.read_text()
wide = sys.argv[2:] == ["--wide"]
if sys.argv[2:] and not wide:
    raise SystemExit("Expected optional --wide argument")
for avc, hevc in (
    ("prores_avc_full_pcm_axi", "prores_hevc_full_pcm_axi"),
    ("avc_pcm_full_encode", "hevc_pcm_full_encode"),
):
    if wrapper.count(avc) != 1:
        raise SystemExit(f"Expected one {avc} in {source.name}")
    wrapper = wrapper.replace(avc, hevc)
if wide:
    for narrow, paired in (
        ("prores_hevc_full_pcm_axi", "prores_hevc_full_pcm_wide_axi"),
        ("hevc_pcm_full_encode codec (", "hevc_pcm_full_encode_wide codec ("),
        ("output logic [7:0] byte_data,", "output logic [16:0] byte_data,"),
        (".byte_valid, .byte_last, .byte_ready, .byte_data,",
         ".beat_valid(byte_valid), .beat_last(byte_last), .beat_ready(byte_ready),\n"
         "        .beat_data(byte_data[15:0]), .beat_keep(keep),"),
    ):
        if wrapper.count(narrow) != 1:
            raise SystemExit(f"Expected one {narrow} in {source.name}")
        wrapper = wrapper.replace(narrow, paired)
    wrapper = wrapper.replace("    hevc_pcm_full_encode_wide codec (",
                              "    logic [1:0] keep;\n"
                              "    assign byte_data[16] = keep[1];\n\n"
                              "    hevc_pcm_full_encode_wide codec (")
Path(sys.argv[1]).write_text(wrapper)
