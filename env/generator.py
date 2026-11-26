"""Constrained-random RV32I programs. Few registers force hazards; every program terminates."""
import random

from rv32 import R, I, SHIFT, LOADS, STORES, BRANCHES

KINDS = {"r": 20, "i": 15, "shift": 8, "load": 18, "store": 14, "upper": 5, "branch": 14, "jal": 3, "jalr": 3}
CORNERS = [0, 1, -1, 2047, -2048]


def program(seed, length=300, weights=KINDS):
    rng = random.Random(seed)

    def reg():
        return f"x{rng.randrange(0, 5)}"

    def imm():
        return rng.choice(CORNERS) if rng.random() < 0.3 else rng.randrange(-2048, 2048)

    lines = ["addi x8, x0, 256"]  # data pointer, never overwritten
    lines += [f"addi x{i}, x0, {imm()}" for i in range(1, 5)]
    for n in range(length):
        lines.append(f"L{n}:")
        kind = rng.choices(list(weights), list(weights.values()))[0]
        ahead = f"L{min(n + rng.randrange(1, 5), length)}"
        if kind == "r":
            lines.append(f"{rng.choice(list(R))} {reg()}, {reg()}, {reg()}")
        elif kind == "i":
            lines.append(f"{rng.choice(list(I))} {reg()}, {reg()}, {imm()}")
        elif kind == "shift":
            lines.append(f"{rng.choice(list(SHIFT))} {reg()}, {reg()}, {rng.choice([0, 31, rng.randrange(32)])}")
        elif kind in ("load", "store"):
            op = rng.choice(list(LOADS if kind == "load" else STORES))
            size = {"b": 1, "h": 2, "w": 4}[op[1]]
            lines.append(f"{op} {reg()}, {rng.randrange(0, 32, size)}(x8)")
        elif kind == "upper":
            lines.append(f"{rng.choice(['lui', 'auipc'])} {reg()}, {rng.randrange(1 << 20)}")
        elif kind == "branch":
            a = reg()
            b = a if rng.random() < 0.25 else reg()
            lines.append(f"{rng.choice(list(BRANCHES))} {a}, {b}, {ahead}")
        elif kind == "jal":
            lines.append(f"jal {reg()}, {ahead}")
        else:  # auipc + jalr; branches only target labels, so the pair is never split
            skip = rng.randrange(0, 3)
            lines += ["auipc x7, 0", f"jalr {reg()}, {8 + 4 * skip}(x7)"]
            lines += [f"addi {reg()}, {reg()}, 1"] * skip
    lines.append(f"L{length}: ebreak")
    return "\n".join(lines)
