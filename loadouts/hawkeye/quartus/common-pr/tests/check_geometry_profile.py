#!/usr/bin/env python3
"""Materialize and compare the legacy and opt-in 1440p Common PR profiles."""
import argparse
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prepare import REPOSITORY, digest, manifest, materialize

BASE_REVISION = 'hawkeye_prores_av1_fit'
GEOMETRY = 'hevc_av1_1440_impl'


def qsf_names(project):
    return {path.stem for path in project.glob('*.qsf')}


def run(assets, repository, profile):
    record = manifest()
    with tempfile.TemporaryDirectory(prefix='hawkeye-common-pr-geometry-') as temporary:
        root = Path(temporary)
        v13 = materialize('v13', assets, root / 'v13', repository).parent
        base = materialize(profile, assets, root / profile, repository).parent
        wide = materialize(profile, assets, root / f'{profile}-p10', repository, geometry_1440=True).parent
        assert qsf_names(wide) == qsf_names(v13) == qsf_names(base) | {GEOMETRY}
        for revision in qsf_names(base):
            name = f'{revision}.qsf'
            assert (base / name).read_bytes() == (wide / name).read_bytes(), name
        for name in record['profiles'][profile]['project_files']:
            assert digest(base / name) == digest(wide / name), name
        qpf = f'{BASE_REVISION}.qpf'
        assert (wide / qpf).read_bytes() == (base / qpf).read_bytes() + f'PROJECT_REVISION = "{GEOMETRY}"\n'.encode()
        assert not (wide / 'pr_static.qdb').exists()
        assert not (wide / 'output_files').exists()
        assert 'QDB_FILE_PARTITION pr_static.qdb -to |' in (wide / f'{GEOMETRY}.qsf').read_text()
        assert 'ENTITY_REBINDING hawkeye_hevc_geometry_persona' in (wide / f'{GEOMETRY}.qsf').read_text()
        geometry_sources = {path.relative_to(wide): digest(path) for path in (wide / 'route-rtl').iterdir()}
        assert len(geometry_sources) == 26
        for path, pin in geometry_sources.items():
            assert digest(v13 / path) == pin, path
        geometry = record['profiles'][profile]['geometry_1440']
        assert digest(wide / qpf) == geometry['qpf']['sha256']
        lane = (wide / 'route-rtl/hevc_geometry_persona_lane.sv').read_text()
        assert re.search(r"OUTPUT_OFFSET = 24'hb40000;", lane)
        assert "identity_persona_id <= persona_reset ? 32'd0 : 32'd10;" in (wide / 'hawkeye_hevc_geometry_persona.sv').read_text()

        broken = root / 'corrupt-assets'
        broken.mkdir()
        for spec in record['external_assets'].values():
            name = spec['filename']
            if name == 'hawkeye_pr_ip.qip':
                (broken / name).write_text('# deliberately different fixture\n')
            else:
                (broken / name).symlink_to((assets / name).resolve(strict=True))
        rejected = root / 'rejected'
        try:
            materialize(profile, broken, rejected, repository, geometry_1440=True)
        except ValueError as error:
            assert 'SHA-256 differs' in str(error)
        else:
            raise AssertionError('Incorrect vendor asset was accepted')
        assert not rejected.exists()
    print(f'COMMON_PR_GEOMETRY_SOURCE_PASS v13=4 {profile}=3 {profile}-p10=4 geometry_files=26 vendor_assets=11')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('assets', type=Path)
    parser.add_argument('--shared-repo', type=Path, default=REPOSITORY)
    parser.add_argument('--profile', choices=('v14','v15','v16','v17','v18','v19','v20','v20-r2','v20-r3','v20-r4','v20-r5'), default='v14')
    args = parser.parse_args()
    run(args.assets, args.shared_repo, args.profile)


if __name__ == '__main__':
    main()
