#!/usr/bin/env python3
"""Build libaom 3.8.2 with private, single-thread tile entropy tracing."""

import argparse
from hashlib import file_digest
from pathlib import Path
import subprocess
import tarfile


ARCHIVE_SHA256 = "08be381e014c3cf508293f9127c8e24cc35262c6e9c805b0a8313cebf99cbcda"
ADAPTIVE = r'''  if (enc == hawkeye_trace_tile && hawkeye_trace)
    fprintf(hawkeye_trace, "S %u %u %d %d\n", fl, fh, s, nsyms);'''
BINARY = r'''  if (enc == hawkeye_trace_tile && hawkeye_trace)
    fprintf(hawkeye_trace, "S %u %u %d 2\n", val ? f : 32768u, val ? 0u : f, val);'''
START = r'''  const char *path = getenv("A5_TOKEN_TRACE");
  if (path && !hawkeye_trace) {
    hawkeye_trace = fopen(path, "w");
    if (!hawkeye_trace) abort();
  }
  if (hawkeye_trace) {
    hawkeye_trace_tile = &w->ec;
    fputs("T\n", hawkeye_trace);
  }'''
END = r'''  if (hawkeye_trace) {
    fprintf(hawkeye_trace, "E %u ", bytes);
    for (uint32_t i = 0; i < bytes; ++i) fprintf(hawkeye_trace, "%02x", data[i]);
    fputc('\n', hawkeye_trace);
    hawkeye_trace_tile = NULL;
  }
'''


def insert_at_entry(source, function, hook):
    beginning = source.index("{", source.index(function)) + 1
    return source[:beginning] + "\n" + hook + source[beginning:]


def instrument(source):
    entropy = source / "aom_dsp/entenc.c"
    text = entropy.read_text()
    entry = text.index("static void od_ec_encode_q15")
    declarations = "#include <stdio.h>\nextern FILE *hawkeye_trace;\nextern od_ec_enc *hawkeye_trace_tile;\n"
    text = text[:entry] + declarations + text[entry:]
    text = insert_at_entry(text, "static void od_ec_encode_q15", ADAPTIVE)
    entropy.write_text(insert_at_entry(text, "void od_ec_encode_bool_q15", BINARY))

    writer = source / "aom_dsp/bitwriter.c"
    text = writer.read_text()
    entry = text.index("void aom_start_encode")
    declarations = "#include <stdio.h>\n#include <stdlib.h>\nFILE *hawkeye_trace;\nod_ec_enc *hawkeye_trace_tile;\n"
    text = text[:entry] + declarations + text[entry:]
    text = insert_at_entry(text, "void aom_start_encode", START)
    entry = text.index("  w->pos = bytes;", text.index("int aom_stop_encode"))
    writer.write_text(text[:entry] + END + text[entry:])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="unmodified Ubuntu aom_3.8.2.orig.tar.gz")
    parser.add_argument("output", type=Path, help="new private build directory")
    args = parser.parse_args()
    with args.archive.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != ARCHIVE_SHA256:
            parser.error("archive differs from the pinned libaom source")
    output = args.output.resolve()
    output.mkdir()
    with tarfile.open(args.archive) as archive:
        archive.extractall(output, filter="data")
    source, build = output / "aom-3.8.2", output / "build"
    instrument(source)
    subprocess.run(["cmake", "-S", source, "-B", build, "-DCMAKE_BUILD_TYPE=Release",
                    "-DAOM_TARGET_CPU=generic", "-DENABLE_TESTS=0", "-DENABLE_DOCS=0"], check=True)
    subprocess.run(["cmake", "--build", build, "--target", "aomenc", "--parallel", "4"], check=True)
    print(build / "aomenc")


if __name__ == "__main__":
    main()
