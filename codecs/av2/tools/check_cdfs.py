"""Cross-check the block model’s Q15 boundaries against AV2 v1.0.0 §9."""
import hashlib
from ast import literal_eval
from pathlib import Path
from random import Random
import sys
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'model'))
import encoder
from av2_range import _INCREMENTS


def tables():
    local = HERE/'build/tables'
    local.mkdir(exist_ok=True, parents=True)
    result = {}
    for record in (HERE/'cdf.sha256').read_text().splitlines():
        sha, name = record.split()
        path = local/name
        if path.is_file():
            data = path.read_bytes()
        else:
            url = f'https://av2.aomedia.org/v1.0.0/attachments/{name}'
            with urlopen(url, timeout=30) as response:
                data = response.read()
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError(f'Unexpected AV2 table digest for {name}')
        if not path.exists():
            path.write_bytes(data)
        text = data.decode().split('=',1)[1].strip().rstrip(';')
        result[name.removeprefix('default_').split('.')[0].removesuffix('_cdf')] = (
            literal_eval(text.replace('{','[').replace('}',']')))
    return result


def check():
    t = tables()
    for n, row in _INCREMENTS.items():
        assert list(row) == t['prob_inc'][n-2][:n]
    # Last two entries per row hold the adaptation parameter and counter.
    rows = set()
    def add(row):
        assert row[-1] == 0
        cdf = tuple(row[:-2])
        rows.add(cdf)
        return cdf
    # §8.3.2. Partition contexts use left*2+above where each flag tests if
    # the adjacent 16x16 leaf is smaller in the corresponding dimension.
    for depth, table in enumerate(encoder.SPLIT):
        for edge, values in enumerate(table):
            ctx = (edge >> 1) + (edge & 1)*2*(depth != 3)
            split = add(t['do_split'][0][(12,12,8,8)[depth]+ctx])
            rect = add(t['rect_type'][0][(24,20,12,8)[depth]+ctx])
            assert values == (split[0], rect[0])
    add(t['do_split'][0][4])
    add(t['y_mode_set'])
    add(t['y_mode_index'][0])
    add(t['uv_mode_cfl_not_allowed'][0])
    add(t['is_inter'][0])
    for ctx in range(3):
        add(t['single_mode'][ctx])
        add(t['drl_mode'][0][ctx])
        add(t['skip'][ctx])
        add(t['dc_sign'][0][0][0][ctx])
    add(t['inter_tx_type_set3'][1][2])
    for inter in (0,1):
        add(t['txb_skip'][0][inter][2][0])
        for ctx in range(3):
            add(t['txb_skip'][0][inter][1][6+ctx])
            add(t['v_txb_skip'][0][inter*6+ctx])
        add(t['eob_pt_256'][0][inter])
    add(t['eob_pt_64'][0][2])
    add(t['coeff_base_lf_eob'][0][2][0])
    add(t['coeff_base_lf_eob_uv'][0][0])
    add(t['coeff_br_lf'][0][0])
    rng = Random(477)
    levels = [tuple(rng.choice((0,0,0,0,-11,22)) for _ in range(3)) for _ in range(8160)]
    observed = {cdf for key in (True,False)
                for _,cdf in encoder.symbols(levels,key) if cdf is not None}
    assert observed == rows, (observed - rows, rows - observed)
    print(f'AV2_DEFAULT_CDFS_PASS unique_rows={len(rows)} files={len(t)}')


if __name__ == '__main__':
    check()
