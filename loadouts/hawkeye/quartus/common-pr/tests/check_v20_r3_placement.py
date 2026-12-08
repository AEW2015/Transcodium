#!/usr/bin/env python3
"""Reconcile R3’s two exact placement edits across all four source revisions."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common_pr_place_guard import verify_placement
from prepare import RECIPE, checked_file, manifest

RX86 = 'pcie|application|rx_sample[86]'
RX146 = 'pcie|application|rx_sample[146]'


def revisions(profile):
    return profile['revisions'] | profile['geometry_1440']['revisions']


def template(spec):
    return checked_file(RECIPE / spec['template'], spec['template_sha256']).read_text()


def main():
    profiles = manifest()['profiles']
    previous, current = [profiles[name] for name in ('v20-r2', 'v20-r3')]
    before = revisions(previous)
    after = revisions(current)
    assert before.keys() == after.keys()
    guard = current['placement_guard']
    required, rectangles = guard['required'], guard['reserved_codec_rectangles']
    old = f'set_location_assignment FF_X11_Y14_N59 -to {{{RX86}}}'
    moved = f'set_location_assignment FF_X11_Y21_N20 -to {{{RX86}}}'
    added = f'set_location_assignment FF_X11_Y16_N59 -to {{{RX146}}}\n'
    assert required[RX86] == 'FF_X11_Y21_N20' and required[RX146] == 'FF_X11_Y16_N59'
    bad_site = 'FF_X13_Y45_N49'
    bad_assignment = added.replace('FF_X11_Y16_N59', bad_site)
    for revision in before:
        original, updated = template(before[revision]), template(after[revision])
        assert original.count(old) == 1 and original.replace(old, moved) + added == updated, revision
        assert verify_placement(updated, required, rectangles) == 61
        try:
            verify_placement(updated.replace(added, bad_assignment), required | {RX146: bad_site}, rectangles)
        except ValueError as error:
            assert str(error) == f'PCIe capture {RX146} at {bad_site} overlaps the codec_region reservation'
        else:
            raise AssertionError(f'Accepted illegal reservation at {revision}')
    print('COMMON_PR_V20_R3_PLACEMENT_PASS revisions=4 checked_pcie_ff_locations=61 required_changes=2 rejected_regions=4')


if __name__ == '__main__':
    main()
