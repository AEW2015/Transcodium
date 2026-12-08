#!/usr/bin/env python3
"""Check that every original V20 reservation conflict is rejected and R2 passes."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common_pr_place_guard import verify_placement
from prepare import RECIPE, checked_file, manifest


def revisions(profile):
    return profile['revisions'] | profile['geometry_1440']['revisions']


def read_template(spec):
    return checked_file(RECIPE / spec['template'], spec['template_sha256']).read_text()


def main():
    profiles = manifest()['profiles']
    rejected, corrected = [profiles[profile] for profile in ('v20', 'v20-r2')]
    guard = corrected['placement_guard']
    required = guard['required']
    rectangles = guard['reserved_codec_rectangles']
    capture, = [name for name in required if name.endswith('ltssmstate_r[1]')]
    rejected_site = 'FF_X13_Y45_N49'
    incorrect = required | {capture: rejected_site}
    for revision, spec in revisions(corrected).items():
        before = read_template(revisions(rejected)[revision])
        after = read_template(spec)
        assert verify_placement(after, required, rectangles) == 60, revision
        old = f'set_location_assignment {rejected_site} -to {{{capture}}}'
        new = f'set_location_assignment {required[capture]} -to {{{capture}}}'
        assert before.count(old) == 1 and before.replace(old, new) == after, revision
        try:
            verify_placement(before, incorrect, rectangles)
        except ValueError as error:
            assert str(error) == f'PCIe capture {capture} at {rejected_site} overlaps the codec_region reservation', error
        else:
            raise AssertionError(f'Enabled original V20 reservation conflict in {revision}')
    print('COMMON_PR_V20_R2_PLACEMENT_PASS revisions=4 exact_pcie_ff_assignments=60 original_conflicts_rejected=4')


if __name__ == '__main__':
    main()
