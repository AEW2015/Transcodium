"""Cross-check the block model’s Q15 boundaries against AV2 v1.0.0 §9."""
import hashlib
from ast import literal_eval
from pathlib import Path
from random import Random
import sys
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'model'))
import ac_symbols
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
    for depth, split_table in enumerate(encoder.SPLIT):
        for edge, values in enumerate(split_table):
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
    add(t['inter_tx_type_set3'][1][2])
    def table(q, mod, name):
        return getattr(mod, name + ('_Q1' if q else ''))

    def check_rows(q, mod, name, default):
        actual = table(q, mod, name)
        expected = tuple(add(v) for v in default)
        assert expected == actual, (q, name, actual, expected)

    # Context 0 covers Q80 for both picture types. Only Q128 inter
    # pictures use context 1. V skip's first index is U activity.
    for q in (0, 1):
        for inter in range(q, 2):
            skip = t['txb_skip'][q][inter]
            y = add(skip[2][0])[0]
            u = tuple(add(v)[0] for v in skip[1][6:9])
            assert y == table(q, encoder, 'Y_ZERO')[inter]
            assert u == table(q, encoder, 'U_ZERO')[inter]
            add(t['eob_pt_256'][q][inter])
        for active_u in (0, 1):
            v = tuple(add(t['v_txb_skip'][q][6*active_u+c])[0] for c in range(3))
            assert v == table(q, encoder, 'V_ZERO')[active_u]
        dc_sign = tuple(add(v)[0] for v in t['dc_sign'][q][0][0])
        assert dc_sign == table(q, encoder, 'DC_SIGN')
        add(t['eob_pt_64'][q][2])
        add(t['coeff_base_lf_eob'][q][2][0])
        add(t['coeff_base_lf_eob_uv'][q][0])
        add(t['coeff_br_lf'][q][0])
    rng = Random(477)
    levels = [tuple(rng.choice((0,0,0,0,-11,22)) for _ in range(3)) for _ in range(8160)]
    observed = {cdf for key, q in ((True, 0), (False, 0), (False, 1))
                for _,cdf in encoder.symbols(levels,key,q) if cdf is not None}
    assert observed == rows, (observed - rows, rows - observed)
    # AC 2D luma tables for txSzCtx=2, tcqState=0, scan positions 0..63.
    for q in (0, 1):
        check_rows(q, encoder, 'EOB', t['eob_pt_256'][q][:2] + [t['eob_pt_64'][q][2]])
        check_rows(q, encoder, 'BASE', [t['coeff_base_lf_eob'][q][2][0],
                                        t['coeff_base_lf_eob_uv'][q][0]])
        assert add(t['eob_extra'][q])[0] == table(q, ac_symbols, 'EOB_EXTRA')
        check_rows(q, ac_symbols, 'EOB', t['eob_pt_256'][q][:2])
        check_rows(q, ac_symbols, 'LAST_LF', t['coeff_base_lf_eob'][q][2][:2])
        check_rows(q, ac_symbols, 'LAST', t['coeff_base_eob'][q][2][:3])
        check_rows(q, ac_symbols, 'BASE_LF', [v[0] for v in t['coeff_base_lf'][q][2][:21]])
        check_rows(q, ac_symbols, 'BASE', [v[0] for v in t['coeff_base'][q][2][:15]])
        check_rows(q, ac_symbols, 'BR_LF', t['coeff_br_lf'][q])
        check_rows(q, ac_symbols, 'BR', t['coeff_br'][q])
    print(f'AV2_DEFAULT_CDFS_PASS unique_rows={len(rows)} files={len(t)}')


if __name__ == '__main__':
    check()
