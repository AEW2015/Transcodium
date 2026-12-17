"""Refine the Q128 drone quantizer in a private copy of the staged AV2 RTL."""
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile


def apply(rtl: Path):
    """Preserve the first two AC diagonals and spend fewer bits on weak texture."""
    path = rtl / 'av2_ac_predict.sv'
    data = path.read_bytes()
    if sha256(data).hexdigest() != '68a6fd655b882ac10812ec470f82f22e7ff65804aacf9f19f3b4c2aef83eb409':
        raise ValueError('Expected the adaptive Q128 predictor')
    src = data.decode()
    # AC scan positions 1..5 use the original gain and key rounding.
    # Beyond those diagonals, compensate the retained frequencies by 1/8
    # and round keyframe ties toward zero to suppress weak AC levels.
    # Neither the decoder step nor the escape/anchor logic changes.
    edits = (
        ("wire [7:0] boost = DETAIL ? (magnitude + 8'd16) >> 5 : 8'd0;",
         "wire [7:0] boost = !DETAIL ? 8'd0 : pos <= 5 ? (magnitude + 8'd16) >> 5 : (magnitude + 8'd4) >> 3;"),
        ("((fine + 8'd2) >> 2)", "((fine + (pos <= 5 ? 8'd2 : 8'd1)) >> 2)"),
    )
    for old, new in edits:
        if src.count(old) != 1:
            raise ValueError(f'Unexpected predictor near {old!r}')
        src = src.replace(old, new)
    with NamedTemporaryFile(dir=rtl, delete=False) as output:
        output.write(src.encode())
    tmp = Path(output.name)
    tmp.chmod(path.stat().st_mode & 0o777)
    tmp.replace(path)
