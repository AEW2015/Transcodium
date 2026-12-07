#!/usr/bin/env python3
"""Reproduce checked native camera oracles from an actual RTL scaler capture."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import subprocess

from board_top import HERE, QUARTUS, HELPER, check_decoders, checked, require


def write_packet(path, data, row):
    require(len(data) == row['bytes'] and sha256(data).hexdigest() == row['sha256'],
            f'packet size or hash differs at {path.name}')
    path.write_bytes(data)


def stage_source(work, output, receipt):
    fixture = json.loads((work / 'fixture.json').read_text())
    original = receipt['source_packets']
    require(fixture['clip_sha256'] == receipt['source_clip_sha256'], 'source clip differs')
    with (work / 'input.prores').open('rb') as stream:
        for index, row in enumerate(original):
            write_packet(output / f'frame-{index}.prores', stream.read(row['bytes']), row)
        require(not stream.read(1), 'extra ProRes packets in the fixture')

    capture = checked(work / 'p1-hd/rtl-1080p.nv12', receipt['rtl_scaled_nv12_sha256'])
    luma_bytes = 1920 * 1080
    frame_bytes = luma_bytes * 3 // 2
    require(capture.stat().st_size == len(original) * frame_bytes, 'scaler capture extent differs')
    # Re-layout the RTL surface from NV12 into I420 without changing sample values or geometry.
    planar = output / 'rtl-scaled.i420'
    with capture.open('rb') as src, planar.open('wb') as dst:
        for _ in original:
            frame = src.read(frame_bytes)
            chroma = frame[luma_bytes:]
            dst.write(frame[:luma_bytes] + chroma[::2] + chroma[1::2])
    return planar


def av1_encode(output, planar, verilator, source, driver):
    tool = HELPER['resolve_tool'](verilator)
    obj = output / 'obj'
    model = 'av1_dc_gop1080'
    command = [tool, '--cc', '--exe', '--build', '-j', '2', '--Mdir', obj, '--top-module', model,
               source('av1_tile_range_writer.sv'), source(f'{model}.sv'), driver]
    HELPER['run_logged'](command, output, output / 'av1-build.log', HELPER['verilator_environment'](tool))
    encoded, recon = output / 'reference.obu', output / 'av1-reconstructed.i420'
    HELPER['run_logged']([obj / f'V{model}', planar, encoded, recon], output, output / 'av1-encode.log')
    return encoded, recon


def hevc_encode(output, planar, source):
    pcm = run_path(str(HERE.parents[1] / 'transcoder/hevc/replay_pcm.py'))
    header = bytes.fromhex(source('header.hex').read_text())
    prefix = [bytes.fromhex(line) for line in source('prefixes.hex').read_text().splitlines()]
    encoded = output / 'reference.hevc'
    block = pcm['CTU_BYTES']
    with planar.open('rb') as src, encoded.open('wb') as dst:
        while frame := src.read(pcm['FRAME_BYTES']):
            samples = pcm['to_ctus'](frame)
            body = b''.join(prefix[min(index, len(prefix) - 1)] + samples[offset:offset + block]
                            for index, offset in enumerate(range(0, len(samples), block)))
            dst.write(header + pcm['escape'](body + pcm['END']))
    return encoded


def generate(args):
    receipt = json.loads((HERE / 'board.json').read_text())
    inputs = receipt['oracle_generation']
    recipe = QUARTUS / 'prores-hevc-1080p'
    manifest = json.loads(checked(recipe / 'manifest.json', inputs['common_manifest_sha256']).read_text())
    driver = checked(HERE / 'av1_dc_gop1080_tb.cpp', inputs['av1_reference_testbench_sha256'])

    def source(name):
        relative = f'pcm-rtl/{name}'
        return checked(recipe / relative, manifest['source_files'][relative])

    output = args.output.resolve()
    output.mkdir()
    planar = stage_source(args.work, output, receipt)
    av1, av1_recon = av1_encode(output, planar, args.verilator, source, driver)
    hevc = hevc_encode(output, planar, source)
    result = {'frames': len(receipt['source_packets']), 'capture_sha256': receipt['rtl_scaled_nv12_sha256']}
    for route, ext, codec, elementary, recon in (('p1', 'obu', 'av1', av1, av1_recon),
                                                 ('p4', 'hevc', 'hevc', hevc, planar)):
        entry = receipt['routes'][route]
        expected = entry['encoded_oracles']
        checked(elementary, expected['elementary_sha256'])
        decoded = expected['decoded_i420_sha256']
        checked(recon, decoded)
        check_decoders(elementary, ext, dict.fromkeys(entry['proof']['stock_decoder_i420_sha256'], decoded),
                       args.ffmpeg, args.dec265)
        with elementary.open('rb') as stream:
            for index, row in enumerate(expected['frames']):
                write_packet(output / f'frame-{index}.{ext}', stream.read(row['bytes']), row)
        result[codec] = expected
    (output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(output / 'result.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path, help='Six-picture work directory from run.py with a completed P1 scaler replay')
    parser.add_argument('output', type=Path)
    parser.add_argument('--verilator', default='verilator')
    parser.add_argument('--ffmpeg', default='ffmpeg')
    parser.add_argument('--dec265', default='dec265')
    try:
        generate(parser.parse_args())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
