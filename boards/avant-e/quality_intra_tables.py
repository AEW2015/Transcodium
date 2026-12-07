# SPDX-License-Identifier: 0BSD
"""Extract normative coefficient tables from a local AV1 specification HTML."""

import html
import json
import re

TABLE_NAMES = (
    "Default_Scan_32x32",
    "Default_Scan_16x16",
    "Coeff_Base_Ctx_Offset",
    "Sig_Ref_Diff_Offset",
    "Mag_Ref_Offset_With_Tx_Class",
    "Default_Eob_Pt_1024_Cdf",
    "Default_Eob_Extra_Cdf",
    "Default_Coeff_Base_Cdf",
    "Default_Coeff_Base_Eob_Cdf",
    "Default_Coeff_Br_Cdf",
    "Default_Dc_Sign_Cdf",
    "Default_Txb_Skip_Cdf",
    "Default_Eob_Pt_256_Cdf",
)


def parse_table(text, name):
    declaration = re.search(rf"\b{name}(?:\s*\[[^\]]+\])+\s*=\s*\{{", text)
    if not declaration:
        raise ValueError(f"Missing AV1 table {name}")
    start = declaration.end() - 1
    depth = 0
    for end in range(start, len(text)):
        depth += (text[end] == "{") - (text[end] == "}")
        if depth == 0:
            body = text[start:end+1]
            body = re.sub(r"(\d+)\s*\*\s*(\d+)", lambda match: str(int(match[1]) * int(match[2])), body)
            body = re.sub(r",\s*}", "}", body)
            return json.loads(body.replace("{", "[").replace("}", "]"))
    raise ValueError(f"Missing closing brace for AV1 table {name}")


def load_tables(spec_html):
    text = html.unescape(re.sub(r"<[^>]+>", "", spec_html.read_text(encoding="utf-8")))
    return {name: parse_table(text, name) for name in TABLE_NAMES}
