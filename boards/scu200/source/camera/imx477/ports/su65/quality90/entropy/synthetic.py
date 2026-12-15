"""Emit 64-block tiles for three dense, low-frequency coefficient patterns."""
import sys
from pathlib import Path


def levels():
    # The first 28 entries (diagonals 0..6) and 6 entries (0..2)
    # are all active on Y and each chroma plane, respectively.
    for frame in range(3):
        for block in range(64):
            for plane in range(3):
                size, diagonals = (16, 7) if plane == 0 else (8, 3)
                for row in range(size):
                    for column in range(size):
                        value = 0
                        if row + column < diagonals:
                            value = -1 if (row + block + frame + plane) & 1 else 1
                        yield value


if __name__ == "__main__":
    Path(sys.argv[1]).write_text("".join(f"{v}\n" for v in levels()))
