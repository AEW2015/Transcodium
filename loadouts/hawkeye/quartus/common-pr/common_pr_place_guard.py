"""Check PCIe assignments against the Common PR reserved codec placement region."""
import re

REGION = re.compile(r'^set_instance_assignment -name PLACE_REGION "([^"]+)" -to codec_region\s*$', re.M)
RESERVED = re.compile(r'^set_instance_assignment -name RESERVE_PLACE_REGION ON -to codec_region\s*$', re.M)
FF_SITE = re.compile(r'FF_X(\d+)_Y(\d+)_N(\d+)')
PCIE_LOCATION = re.compile(r'^set_location_assignment (FF_X\d+_Y\d+_N\d+) -to \{(pcie\|[^}]+)}\s*$', re.M)


def codec_rectangles(qsf):
    places = REGION.findall(qsf)
    if len(places) != 1 or len(RESERVED.findall(qsf)) != 1:
        raise ValueError('Expected one reserved codec_region placement assignment')
    rectangles = []
    for field in places[0].split(';'):
        match = re.fullmatch(r'X(\d+) Y(\d+) X(\d+) Y(\d+)', field.strip())
        if not match:
            raise ValueError(f'Unsupported codec placement rectangle {field!r}')
        x0, y0, x1, y1 = map(int, match.groups())
        if x1 < x0 or y1 < y0:
            raise ValueError(f'Reversed codec placement rectangle {field!r}')
        rectangles.append((x0,y0,x1,y1))
    return rectangles


def inside(site, rectangles):
    coordinate = FF_SITE.fullmatch(site)
    if not coordinate:
        raise ValueError(f'Unsupported Arria 10 register site {site!r}')
    x, y, _ = map(int, coordinate.groups())
    return any(x0 <= x <= x1 and y0 <= y <= y1 for x0,y0,x1,y1 in rectangles)


def verify_placement(qsf, required, rectangles):
    actual_region = codec_rectangles(qsf)
    if [list(row) for row in actual_region] != rectangles:
        raise ValueError('Reserved codec placement rectangles changed')
    pairs = PCIE_LOCATION.findall(qsf)
    assignments = {name:site for site,name in pairs}
    if len(assignments) != len(pairs) or len(set(assignments.values())) != len(assignments):
        raise ValueError('Repeated PCIe capture target or register site')
    for name,site in required.items():
        if assignments.get(name) != site:
            raise ValueError(f'Expected PCIe capture {name} at {site}')
    for name,site in assignments.items():
        if inside(site, actual_region):
            raise ValueError(f'PCIe capture {name} at {site} overlaps the codec_region reservation')
    return len(assignments)
