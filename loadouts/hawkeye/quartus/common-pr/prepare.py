#!/usr/bin/env python3
"""Prepare all verified Quartus revisions of one HawkEye Common PR source profile."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile

RECIPE = Path(__file__).resolve().parent
REPOSITORY = RECIPE.parents[3]
ASSET = re.compile(r'@([A-Za-z0-9_]+)@')


from common_pr_place_guard import verify_placement


def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def checked_file(path, expected):
    path = path.resolve(strict=True)
    actual = digest(path)
    if actual != expected:
        raise ValueError(f'SHA-256 differs for {path}. Expected {expected}, found {actual}')
    return path


def relative(name):
    path = Path(name)
    if not name or path.is_absolute() or '..' in path.parts:
        raise ValueError(f'Invalid recipe-relative path {name!r}')
    return path


def tcl_path(path):
    text = str(path)
    if '\n' in text or '\r' in text:
        raise ValueError(f'Quartus file paths must fit on one line: {text!r}')
    return '"' + re.sub(r'(["\\\[\]\$])', r'\\\1', text) + '"'


def manifest():
    record = json.loads((RECIPE / 'manifest.json').read_text())
    if record['schema_version'] != 1:
        raise ValueError('Unsupported Common PR recipe version')
    return record


def checked_source(spec, repository):
    roots = {'repo': repository, 'recipe': RECIPE}
    return checked_file(roots[spec['layer']] / relative(spec['path']), spec['sha256'])


def materialize(profile_name, assets, output, repository=REPOSITORY, geometry_1440=False):
    record = manifest()
    profile = record['profiles'][profile_name]
    project_files = profile['project_files']
    revisions = profile['revisions']
    archived_qpf = checked_file(RECIPE / relative(profile['qpf']['path']), profile['qpf']['sha256'])
    qpf = archived_qpf
    if geometry_1440:
        extra = profile.get('geometry_1440')
        if extra is None:
            raise ValueError(f'{profile_name} does not have an optional 1440p revision')
        qpf = checked_file(RECIPE / relative(extra['qpf']['path']), extra['qpf']['sha256'])
        geometry_revisions = extra['revisions']
        additions = ''.join(f'PROJECT_REVISION = "{revision}"\n' for revision in geometry_revisions).encode()
        if qpf.read_bytes() != archived_qpf.read_bytes() + additions:
            raise ValueError('The 1440p QPF must append only its implementation revision')
        if revisions.keys() & geometry_revisions.keys() or project_files.keys() & extra['project_files'].keys():
            raise ValueError('The 1440p revision may only add project inputs')
        revisions = revisions | geometry_revisions
        project_files = project_files | extra['project_files']
    sources = {relative(name): checked_source(spec, repository) for name, spec in project_files.items()}
    checked_assets = {}
    for name in profile['direct_asset_keys']:
        spec = record['external_assets'][name]
        checked_assets[name] = checked_file(assets / relative(spec['filename']), spec['sha256'])
    project = record['project']
    qsf = {}
    placement = profile.get('placement_guard')
    for revision, spec in revisions.items():
        template = checked_file(RECIPE / relative(spec['template']), spec['template_sha256']).read_text()
        if len(template.splitlines()) != spec['ordered_assignment_lines']:
            raise ValueError(f'{revision} template line inventory changed')
        if placement:
            verify_placement(template, placement['required'], placement['reserved_codec_rectangles'])
        for operand, pin in spec['source_pins'].items():
            asset = ASSET.fullmatch(operand)
            if asset:
                actual = digest(checked_assets[asset[1]])
            elif operand == f'{project}.qpf':
                actual = digest(archived_qpf if revision in profile['revisions'] else qpf)
            else:
                actual = digest(sources[relative(operand)])
            if actual != pin:
                raise ValueError(f'{revision} source pin does not match: {operand}')
        for match in set(ASSET.findall(template)):
            if f'@{match}@' not in spec['source_pins']:
                raise ValueError(f'{revision} template uses an asset without a revision pin: {match}')
        qsf[revision] = ASSET.sub(lambda match: tcl_path(checked_assets[match[1]])[1:-1], template)
    output = output.absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f'Use a fresh project directory: {output}')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f'.{output.name}-', dir=output.parent) as scratch:
        staged = Path(scratch) / 'project'
        staged.mkdir()
        for name, source in sources.items():
            destination = staged / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
            checked_file(destination, project_files[name.as_posix()]['sha256'])
        shutil.copyfile(qpf, staged / f'{project}.qpf')
        materialized = {}
        for revision, contents in qsf.items():
            path = staged / f'{revision}.qsf'
            path.write_text(contents)
            materialized[revision] = {'qsf_sha256': digest(path),
                                      'original_qsf_sha256': revisions[revision]['original_qsf_sha256']}
        prepared = {'profile': profile_name, 'project': project, 'device': record['device'],
                    'quartus': record['quartus'], 'expected_base_id': profile['base_id'],
                    'lab_source_seal_sha256': profile['lab_source_seal_sha256'], 'revisions': materialized,
                    'source_files_verified': len(sources), 'routed_timing_pass': False, 'hardware_run': False}
        if geometry_1440:
            prepared['geometry_1440'] = {'revision': 'hevc_av1_1440_impl', 'persona_id': 10,
                                        'qpf_sha256': digest(qpf), 'requires_qualified_static_qdb': True}
        (staged / 'preparation.json').write_text(json.dumps(prepared, indent=2) + '\n')
        staged.rename(output)
    return output / f'{project}.qpf'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', choices=manifest()['profiles'], help='Checked Common PR source version')
    parser.add_argument('assets', type=Path, help='Directory of pinned external Quartus files or symlinks')
    parser.add_argument('output', type=Path, help='Fresh generated project directory')
    parser.add_argument('--shared-repo', type=Path, default=REPOSITORY, help='Repository root providing shared author sources')
    parser.add_argument('--geometry-1440', action='store_true', help='Add the HEVC to AV1 persona 10 revision on a compatible profile')
    args = parser.parse_args()
    try:
        print(materialize(args.profile, args.assets, args.output, args.shared_repo, geometry_1440=args.geometry_1440))
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
