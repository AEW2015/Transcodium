#!/usr/bin/env python3
"""Compose independently tested chroma, Bank A and PCIe cuts on exact f49."""

from argparse import ArgumentParser
import json
from pathlib import Path

import stage_q116_bank_address_and_rx_valid as transport
import stage_q116_chroma_fdct_capture as chroma
from stage_p1_wide_av1 import DECKS, HERE, canonical, paired_sources, sha, verified_linux_inputs, write_profile


PARENT = chroma.BASE
GRANDPARENT = "e0494d26ad3ecaa6b4178439f083b6f4e28f60469b742ceab256f0ea8179e218"
PARENT_SCOPE = "P1 q116 local packet, verification and HIP controls"
SCOPE = "P1 q116 local chroma capture, Bank A address, and HIP valid timing cuts"
RECEIPT_KEY = "f49_timing_receipts_sha256"
SIX = HERE / "p1-q116-local-control-composition-six-model.json"
FULL = HERE / "p1-q116-local-control-composition-full135-model-result.json"
CHROMA = HERE / "p1-q116-chroma-fdct-capture-directed.json"
TRANSPORT = HERE / "p1-q116-f49-bank-address-rx-valid-directed.json"
RECEIPTS = (SIX, FULL, CHROMA, TRANSPORT)


def receipt_hashes():
    return {path.name: sha(path.read_bytes()) for path in RECEIPTS}


def approved_changes():
    chroma_proof = json.loads(CHROMA.read_bytes())
    transport_proof = json.loads(TRANSPORT.read_bytes())
    if (chroma_proof['base_id'] != PARENT or transport_proof['parent_base_id'] != PARENT or
            chroma_proof['physical_hardware'] or transport_proof['physical_hardware'] or
            transport_proof['control_sta_sha256'] != transport.STA_SHA or
            not chroma_proof['aborted_staged_final_group_without_output'] or
            not transport_proof['expected_same_input_to_output_cycles']):
        raise ValueError("expected isolated proof of the exact chroma and transport source changes")
    expected = {**chroma_proof['candidate_source_sha256'], **transport_proof['candidate_source_sha256']}
    if expected.keys() != {*(str(name) for name in chroma.CONTROLS), *transport.CONTROL}:
        raise ValueError("the proof scope must contain only four checked timing sources")
    return expected


def oracle_matches(identity):
    if (identity.get('parent') != PARENT or identity.get('scope') != SCOPE or
            identity.get(RECEIPT_KEY) != receipt_hashes()):
        return False
    expected = approved_changes()
    rtl = identity['rtl_changes_sha256']
    if any(rtl.get(name) != digest for name, digest in expected.items()):
        return False
    # Reconstruct the exact f49 preimage. The two staged transform files and
    # RX transport were explicit f49 changes. Its donor address source was not.
    parent_rtl = {name: digest for name, digest in rtl.items() if name not in expected}
    parent_rtl.update({str(name): digest for name, digest in chroma.CONTROLS.items()})
    parent_rtl[transport.PAYLOAD] = transport.CONTROL[transport.PAYLOAD]
    parent = {name: value for name, value in identity.items() if name != RECEIPT_KEY}
    parent.update(parent=GRANDPARENT, scope=PARENT_SCOPE, rtl_changes_sha256=parent_rtl)
    return sha(canonical(parent)) == PARENT


def check_parent_models(campaign, profile):
    six_path, full_path = (campaign / folder / "result.json" for folder in ("six", "full135"))
    six_raw, full_raw = (json.loads(path.read_bytes()) for path in (six_path, full_path))
    six, full = (json.loads(path.read_bytes()) for path in (SIX, FULL))
    preps = profile['preparation_sha256']
    if (six['candidate_raw_model_sha256'] != sha(six_path.read_bytes()) or
            full['full_model_receipt_sha256'] != sha(full_path.read_bytes()) or
            six['capture_sha256'] != profile['source_identity']['av1_sequence_header']['camera_six_capture_sha256'] or
            not full['original_timestamps_verified_at_retirement']):
        raise ValueError("the completed original-camera captures differ from the sealed f49 parent evidence")
    for raw, sealed, count in ((six_raw, six, 6), (full_raw, full, 135)):
        if (raw['base_id'] != sealed['base_id'] or raw['base_id'] != PARENT or raw['frames'] != count or
                raw['distinct_source_pictures'] != count or raw['physical_hardware'] or raw['misses_50ms'] or
                raw['fps_first_to_last'] <= 30 or raw['capture_sha256'] != sealed['capture_sha256'] or
                raw['candidate_preparation_sha256'] != preps['model-project']):
            raise ValueError(f"invalid original {count}-picture f49 model")


def stage(campaign, output):
    control = campaign / "paired"
    base, preparations, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_bytes())
    identity = profile['source_identity']
    preps = {kind: sha((control / kind / "preparation.json").read_bytes()) for kind in DECKS}
    sta = control / "fit-project/output_files/hawkeye_prores_av1_fit.sta.rpt"
    if (base != PARENT or profile['base_id'] != base or sha(canonical(identity)) != base or
            profile['preparation_sha256'] != preps or sha(sta.read_bytes()) != transport.STA_SHA):
        raise ValueError("expected exact routed f49 and its matching model source deck")
    check_parent_models(campaign, profile)
    changes_by_deck = []
    for kind in DECKS:
        project = control / kind
        new_rtl = {str(name): data for name, data in chroma.sources(project).items()}
        new_rtl.update(transport.sources(project))
        changes_by_deck.append(new_rtl)
    changes = changes_by_deck[0]
    expected = approved_changes()
    if changes != changes_by_deck[1] or {name: sha(data) for name, data in changes.items()} != expected:
        raise ValueError("the independently tested f49 timing sources differ between fit and model decks")
    host, firmware = verified_linux_inputs(control, identity)
    successor = {**identity, 'parent': base, 'scope': SCOPE, RECEIPT_KEY: receipt_hashes(),
                 'rtl_changes_sha256': {**identity['rtl_changes_sha256'], **expected}}
    if not oracle_matches(successor):
        raise ValueError("the intended changes produce an invalid f49 successor identity")
    return write_profile(control, output, preparations, verify, successor, changes, host, firmware)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    print(stage(args.campaign, args.output)['base_id'])
