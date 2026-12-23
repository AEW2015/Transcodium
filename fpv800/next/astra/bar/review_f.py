"""Strict F candidate audit. Applies only to maps containing the exact BAR predecode."""
import argparse
import json
from pathlib import Path
import sys

from stage import AFTER, BASE, BEFORE, COMPLETER, DMA, HERE, ROOT, candidate, check_completer, digest
sys.path.insert(0, str(ROOT))
from review import audit

NORMALIZED = '6389c0fb1ff81b4387c62c8b22849bb46d2bc7d600fd1ae66f2d1f2663a0bb73'
AUDIT = 'd4f394594d10fa55fdac6bc01a891959f49ce042763101f8bb1b6591b5df4fdd'
CONTROL = '38d0915ef3a98141b9f88c52867a6cb271db2dca830b60ba1ee02c1b5264a9e1'

def normalized_dma(data):
    unsplit = b'!write_large && !pilot_meta && !split;'
    if data.count(unsplit) != 1:
        raise ValueError('Unsplit LPC7 check missing')
    return digest(data.replace(unsplit, b'!write_large;'))

def map_control(rtl, control):
    original = (BASE / DMA).read_bytes()
    # Check the original adaptation against the actual R16Z digest, then
    # permit exactly the transformation tested in the equivalence run.
    if normalized_dma(original) != control['r16z_dma']:
        raise ValueError('Original DMA differs from reviewed R16Z unsplit adaptation')
    check_completer(rtl)
    revised = (rtl / DMA).read_bytes()
    if revised != candidate(original) or normalized_dma(revised) != NORMALIZED:
        raise ValueError('Expected only F BAR read predecode in the original DMA')
    # Only the DMA digest lookup for map_info differs. The original control,
    # every file digest in the new manifest and route checks remain intact.
    return dict(control, r16z_dma=NORMALIZED)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('route', nargs='?', type=Path)
    parser.add_argument('--map', type=Path, required=True)
    parser.add_argument('--before-drc', action='store_true')
    args = parser.parse_args()
    issues = []
    source = Path(audit.__file__).resolve()
    controls = source.with_name('control.json')
    result = dict(scope='map' if not args.route else 'through STA' if args.before_drc else 'through bitgen',
                  check_sha256=audit.sha(Path(__file__)), original_check_sha256=audit.sha(source),
                  control_sha256=audit.sha(controls), stage_sha256=audit.sha(HERE/'stage.py'),
                  issues=issues)
    try:
        mapping = args.map.resolve()
        if mapping.parent != ROOT/'F/build' or not mapping.name.startswith('map_'):
            raise ValueError('Expected a private F candidate map')
        if result['original_check_sha256'] != AUDIT or result['control_sha256'] != CONTROL:
            raise ValueError('Re-review original F audit or control source changes')
        control = json.loads(controls.read_text())
        validated = map_control(mapping/'inputs', control)
        result['map'] = audit.map_info(mapping, validated)
        result['map']['dma_change'] = 'unsplit LPC7 plus F registered BAR read select'
        result['dma_review'] = dict(unsplit_sha256=BEFORE, candidate_sha256=AFTER,
                                    normalized_candidate_sha256=NORMALIZED, completer_sha256=COMPLETER,
                                    original_r16z_sha256=control['r16z_dma'])
        if args.route:
            result['route'] = audit.route_info(args.route, result['map'], control, issues, args.before_drc)
    except (OSError, ValueError, IndexError, KeyError, ZeroDivisionError) as exc:
        issues.append(str(exc))
    result['status'] = 'FAIL_OR_INCOMPLETE' if issues else 'PASS_IN_SCOPE'
    result['limitation'] = 'No route-specific per-arc settling, metastability, protocol or hardware qualification'
    print(json.dumps(result, indent=2))
    return int(bool(issues))

if __name__ == '__main__':
    sys.exit(main())
