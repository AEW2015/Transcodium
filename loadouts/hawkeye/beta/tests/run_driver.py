"""Compile production owner/queue/retirement functions with a mock BAR."""
from pathlib import Path
import argparse
from tempfile import TemporaryDirectory
from contextlib import contextmanager
import subprocess

ROOT=Path(__file__).resolve().parents[1]


@contextmanager
def compiled(sanitize=False, shared=False):
    source=(ROOT/"driver/hawkeye.c").read_text()
    def section(a,b):
        i=source.index(a)
        return source[i:source.index(b,i)]
    with TemporaryDirectory() as temp:
        work=Path(temp)
        (work/"types.inc").write_text(section("#define ENDPOINT","static DEFINE_MUTEX") +
                                     section("#define SESSION_LIMIT","static bool live_ids"))
        (work/"ops.inc").write_text(section("static bool live_mapping","static void quarantine") +
            section("static void quarantine","// The only mailbox") +
            section("/* BAR_SHIFT","static bool native_gen3x1") +
            section("static int wait_state","/* One consistent diagnostic snapshot") +
            section("static void stream_remove","static const struct pci_device_id"))
        flags = ["-g","-fno-omit-frame-pointer","-fsanitize=address,undefined",
                 "-fno-sanitize-recover=all","-no-pie"] if sanitize else []
        if shared:
            flags += ["-fPIC","-shared","-DBRIDGE_TEST"]
        subprocess.run(["cc",*flags,"-pthread","-O2","-std=gnu11","-Wall","-Werror","-I",ROOT/"driver","-I",work,
                        ROOT/"tests/driver_sim.c","-o",work/"sim"],check=True)
        yield work/"sim"


def run(sanitize=False):
    with compiled(sanitize) as sim:
        subprocess.run([sim],check=True,timeout=30,cwd=sim.parent)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sanitize",action="store_true")
    run(parser.parse_args().sanitize)
