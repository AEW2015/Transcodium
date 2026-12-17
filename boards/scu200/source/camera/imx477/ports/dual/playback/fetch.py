#!/usr/bin/env python3
"""Get the three attributed Commons files listed in clips.json, with digest checks."""
import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def check(path, info):
    with path.open('rb') as f:
        if (path.stat().st_size != info['bytes'] or
                file_digest(f, 'sha256').hexdigest() != info['sha256']):
            raise ValueError(f'Unexpected media for {path}, expected {info["sha256"]}')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('out', type=Path)
    folder = p.parse_args().out.resolve()
    m = json.loads(Path(__file__).with_name('clips.json').read_text())
    folder.mkdir(parents=True, exist_ok=True)
    for key in sorted({w['clip'] for w in m['tests'].values()}):
        info = m[key]
        path = folder/info['filename']
        print(info['author'], info['license'], info['source_url'], flush=True)
        if not path.exists():
            with TemporaryDirectory(dir=folder) as tmp:
                download = Path(tmp)/path.name
                subprocess.run(['curl', '--proto', '=https', '--location', '--fail',
                    '--retry', '3', '--max-time', '600', '--output', download, info['download_url']], check=True)
                check(download,info)
                os.link(download,path)
        check(path,info)
    print('MEDIA_PASS')


if __name__ == '__main__':
    main()
