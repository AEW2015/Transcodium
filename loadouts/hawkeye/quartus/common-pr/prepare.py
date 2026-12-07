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


def materialize(profile_name, assets, output, repository=REPOSITORY):
    record = manifest()
    profile = record['profiles'][profile_name]
    sources = {relative(name): checked_source(spec, repository) for name, spec in profile['project_files'].items()}
    checked_assets = {}
    for name in profile['direct_asset_keys']:
        spec = record['external_assets'][name]
        checked_assets[name] = checked_file(assets / relative(spec['filename']), spec['sha256'])
    project = record['project']
    qpf = checked_file(RECIPE / relative(profile['qpf']['path']), profile['qpf']['sha256'])
    qsf = {}
    for revision, spec in profile['revisions'].items():
        template = checked_file(RECIPE / relative(spec['template']), spec['template_sha256']).read_text()
        if len(template.splitlines()) != spec['ordered_assignment_lines']:
            raise ValueError(f'{revision} template line inventory changed')
        for operand, pin in spec['source_pins'].items():
            asset = ASSET.fullmatch(operand)
            if asset:
                actual = digest(checked_assets[asset[1]])
            elif operand == f'{project}.qpf':
                actual = digest(qpf)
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
            checked_file(destination, profile['project_files'][name.as_posix()]['sha256'])
        shutil.copyfile(qpf, staged / f'{project}.qpf')
        materialized = {}
        for revision, contents in qsf.items():
            path = staged / f'{revision}.qsf'
            path.write_text(contents)
            materialized[revision] = {'qsf_sha256': digest(path),
                                      'original_qsf_sha256': profile['revisions'][revision]['original_qsf_sha256']}
        prepared = {'profile': profile_name, 'project': project, 'device': record['device'],
                    'quartus': record['quartus'], 'expected_base_id': profile['base_id'],
                    'lab_source_seal_sha256': profile['lab_source_seal_sha256'], 'revisions': materialized,
                    'source_files_verified': len(sources), 'routed_timing_pass': False, 'hardware_run': False}
        (staged / 'preparation.json').write_text(json.dumps(prepared, indent=2) + '\n')
        staged.rename(output)
    return output / f'{project}.qpf'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', choices=manifest()['profiles'], help='Exact V13 or V14 source revision')
    parser.add_argument('assets', type=Path, help='Directory of pinned external Quartus files or symlinks')
    parser.add_argument('output', type=Path, help='Fresh generated project directory')
    parser.add_argument('--shared-repo', type=Path, default=REPOSITORY, help='Repository root providing shared author sources')
    args = parser.parse_args()
    try:
        print(materialize(args.profile, args.assets, args.output, args.shared_repo))
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
