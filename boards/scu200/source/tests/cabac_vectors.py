"""Generate deterministic HEVC CABAC vectors from an independent arithmetic model."""

import random

LPS = [
    (128,176,208,240),(128,167,197,227),(128,158,187,216),(123,150,178,205),
    (116,142,169,195),(111,135,160,185),(105,128,152,175),(100,122,144,166),
    (95,116,137,158),(90,110,130,150),(85,104,123,142),(81,99,117,135),
    (77,94,111,128),(73,89,105,122),(69,85,100,116),(66,80,95,110),
    (62,76,90,104),(59,72,86,99),(56,69,81,94),(53,65,77,89),
    (51,62,73,85),(48,59,69,80),(46,56,66,76),(43,53,63,72),
    (41,50,59,69),(39,48,56,65),(37,45,54,62),(35,43,51,59),
    (33,41,48,56),(32,39,46,53),(30,37,43,50),(29,35,41,48),
    (27,33,39,45),(26,31,37,43),(24,30,35,41),(23,28,33,39),
    (22,27,32,37),(21,26,30,35),(20,24,29,33),(19,23,27,31),
    (18,22,26,30),(17,21,25,28),(16,20,23,27),(15,19,22,25),
    (14,18,21,24),(14,17,20,23),(13,16,19,22),(12,15,18,21),
    (12,14,17,20),(11,14,16,19),(11,13,15,18),(10,12,15,17),
    (10,12,14,16),(9,11,13,15),(9,11,12,14),(8,10,12,14),
    (8,9,11,13),(7,9,11,12),(7,9,10,12),(7,8,10,11),
    (6,8,9,11),(6,7,9,10),(6,7,8,9),(2,2,2,2),
]


def cabac():
    # H.265 arithmetic tables as integer rows, indexed separately from RTL packing.
    prev = [
        0,0,1,2,2,4,4,5,6,7,8,9,9,11,11,12,13,13,15,15,16,16,18,18,
        19,19,21,21,22,22,23,24,24,25,26,26,27,27,28,29,29,30,30,30,
        31,32,32,33,33,33,34,34,35,35,35,36,36,36,37,37,37,38,38,63,
    ]
    rng = random.Random(632)
    with open("cabac.txt", "w") as f:
        for segment in range(320):
            initial = (0, 508)[segment % 2] if segment < 128 else rng.randrange(510)
            data = [int(b) for b in f"{initial:09b}"] + [rng.randrange(2) for _ in range(800)]
            position = 9
            value, width = initial, 510
            commands = [(0, segment // 2, 0)] if segment < 128 else []
            commands.extend((rng.randrange(3) if i % 4 == 0 else 0, rng.randrange(63), rng.randrange(2))
                            for i in range(75))
            if segment == 1:
                commands = [(2, 0, 0)]  # Directed termination with value 508.
            bins = []
            for mode, probability, mps in commands:
                p, m = probability, mps
                if mode == 0:
                    less = LPS[p][width // 64 - 4]
                    width -= less
                    bin_value = m
                    if value >= width:
                        bin_value = 1 - m
                        value -= width
                        width = less
                        p, m = prev[p], m ^ (p == 0)
                    elif p < 62:
                        p += 1
                elif mode == 1:
                    value = 2 * value + data[position]
                    position += 1
                    bin_value = int(value >= width)
                    value -= width * bin_value
                else:
                    width -= 2
                    bin_value = int(value >= width)
                stop = mode == 2 and bin_value
                if not stop and mode != 1:
                    while width < 256:
                        width *= 2
                        value = 2 * value + data[position]
                        position += 1
                bins.append((mode, probability, mps, bin_value, p, m, position))
                if stop:
                    break
            print(len(bins), position, file=f)
            print(*data[:position], file=f)
            for command in bins:
                print(*command, file=f)


if __name__ == "__main__":
    cabac()
