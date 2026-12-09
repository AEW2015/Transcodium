"""Admit the first chroma coefficient on its successful map-completion edge."""

from hashlib import sha256
from pathlib import Path


HERE = Path(__file__).resolve().parent
OWNER = "avc_cabac_chroma420_residual.sv"
OWNER_SHA = "2aeb3a99c8f45fc1164166eb5d295c16e6828898a75ab7306e29d24101d30751"
BASE = HERE.parent / "chroma_sign_first/sony-au0-chroma-sign-first-vcl4.json"
BASE_SHA = "50a8e2cba29b9354c8e8c12ef9ea06fb6f2a295a965958de3110098171b21706"


def change(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"expected one sealed chroma map-completion anchor for {old!r}")
    return source.replace(old, new)


def owner(original):
    if sha256(original).hexdigest() != OWNER_SHA:
        raise ValueError("first-level launch requires the sealed chroma SIGN-to-FIRST owner")
    text = original.decode()
    text = change(text, "    logic level_ready, level_valid, level_error, level_req, level_rsp_ready;",
                  "    logic level_ready, level_valid, level_error, level_req, level_rsp_ready;\n"
                  "    logic map_finishes, early_level_start;")
    text = change(text, "    // Chroma shares the progressive level binarization.", """    // The first level's context only depends on the block's DC/AC owner.
    // The map still commits the mask and count before the first command issues.
    assign map_finishes = !rst && state == MAP_RESPONSE && bin_rsp_valid && bin_rsp_ready && !bin_rsp_error &&
                          ((map_kind == LAST && bin_rsp_value) ||
                           (map_kind != CBF && !bin_rsp_value && position == terminal - 4'd1));
    assign early_level_start = map_finishes && level_ready;

    // Chroma shares the progressive level binarization.""")
    text = change(text, ".in_valid(state == LEVEL_START), .in_ready(level_ready)",
                  ".in_valid(state == LEVEL_START || map_finishes), .in_ready(level_ready)")
    text = change(text, "                        pending <= block_significant;\n                        state <= LEVEL_START;",
                  "                        pending <= block_significant;\n                        state <= early_level_start ? LEVEL_WAIT : LEVEL_START;")
    text = change(text, "                        pending <= inferred_mask;\n                        state <= LEVEL_START;",
                  "                        pending <= inferred_mask;\n                        state <= early_level_start ? LEVEL_WAIT : LEVEL_START;")
    return text.encode()
