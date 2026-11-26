"""Small RV32I assembler and instruction-set simulator (the reference model for the RTL)."""
import re

R = {"add": (0, 0), "sub": (0, 32), "sll": (1, 0), "slt": (2, 0), "sltu": (3, 0),
     "xor": (4, 0), "srl": (5, 0), "sra": (5, 32), "or": (6, 0), "and": (7, 0)}
I = {"addi": 0, "slti": 2, "sltiu": 3, "xori": 4, "ori": 6, "andi": 7}
SHIFT = {"slli": (1, 0), "srli": (5, 0), "srai": (5, 32)}
LOADS = {"lb": 0, "lh": 1, "lw": 2, "lbu": 4, "lhu": 5}
STORES = {"sb": 0, "sh": 1, "sw": 2}
BRANCHES = {"beq": 0, "bne": 1, "blt": 4, "bge": 5, "bltu": 6, "bgeu": 7}
EBREAK = 0x00100073
MEM_BYTES = 4096


def _reg(text):
    if not re.fullmatch(r"x([0-9]|[12][0-9]|3[01])", text):
        raise ValueError(f"bad register: {text}")
    return int(text[1:])


def _imm(value, bits):
    if not -(1 << (bits - 1)) <= value < (1 << (bits - 1)):
        raise ValueError(f"immediate {value} does not fit in {bits} bits")
    return value & ((1 << bits) - 1)


def _i(op, rd, f3, rs1, imm):
    return (imm << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op


def encode(name, args, pc, labels):
    def target(text):
        return labels[text] - pc if text in labels else int(text, 0)

    if name == "ebreak":
        return EBREAK
    if name in R:
        rd, a, b = map(_reg, args)
        f3, f7 = R[name]
        return (f7 << 25) | (b << 20) | (a << 15) | (f3 << 12) | (rd << 7) | 0x33
    if name in I:
        return _i(0x13, _reg(args[0]), I[name], _reg(args[1]), _imm(int(args[2], 0), 12))
    if name in SHIFT:
        f3, f7 = SHIFT[name]
        amount = int(args[2], 0)
        if not 0 <= amount < 32:
            raise ValueError("shift amount out of range")
        return _i(0x13, _reg(args[0]), f3, _reg(args[1]), (f7 << 5) | amount)
    if name in LOADS or name in STORES or name == "jalr":
        offset, base = re.fullmatch(r"(-?\w+)\((x\d+)\)", args[1]).groups()
        imm, rs1, reg = _imm(int(offset, 0), 12), _reg(base), _reg(args[0])
        if name in LOADS:
            return _i(0x03, reg, LOADS[name], rs1, imm)
        if name == "jalr":
            return _i(0x67, reg, 0, rs1, imm)
        return (((imm >> 5) << 25) | (reg << 20) | (rs1 << 15) | (STORES[name] << 12)
                | ((imm & 31) << 7) | 0x23)
    if name in BRANCHES:
        a, b, m = _reg(args[0]), _reg(args[1]), _imm(target(args[2]), 13)
        return (((m >> 12) << 31) | (((m >> 5) & 63) << 25) | (b << 20) | (a << 15)
                | (BRANCHES[name] << 12) | (((m >> 1) & 15) << 8) | (((m >> 11) & 1) << 7) | 0x63)
    if name in ("lui", "auipc"):
        value = int(args[1], 0)
        if not 0 <= value < (1 << 20):
            raise ValueError("upper immediate out of range")
        return (value << 12) | (_reg(args[0]) << 7) | (0x37 if name == "lui" else 0x17)
    if name == "jal":
        m = _imm(target(args[1]), 21)
        return (((m >> 20) << 31) | (((m >> 1) & 0x3FF) << 21) | (((m >> 11) & 1) << 20)
                | (((m >> 12) & 0xFF) << 12) | (_reg(args[0]) << 7) | 0x6F)
    raise ValueError(f"unknown instruction: {name}")


def assemble(source):
    labels, lines = {}, []
    for raw in source.splitlines():
        line = raw.split("#")[0].strip()
        while ":" in line:
            label, line = line.split(":", 1)
            labels[label.strip()] = 4 * len(lines)
            line = line.strip()
        if line:
            lines.append(line)
    words = []
    for i, line in enumerate(lines):
        name, *rest = line.split(None, 1)
        args = [a.strip() for a in rest[0].split(",")] if rest else []
        words.append(encode(name, args, 4 * i, labels))
    return words


def _sext(value, bits):
    return value - (1 << bits) if value >> (bits - 1) & 1 else value


def simulate(words, max_steps=100_000, trace=None):
    """Execute one instruction at a time until EBREAK. Returns (registers, memory, count)."""
    x, mem, pc = [0] * 32, bytearray(MEM_BYTES), 0
    for step in range(max_steps):
        ir = words[pc // 4]
        op, rd, f3 = ir & 127, ir >> 7 & 31, ir >> 12 & 7
        a, b, f7 = x[ir >> 15 & 31], x[ir >> 20 & 31], ir >> 25
        imm_i = _sext(ir >> 20, 12)
        nxt, out = pc + 4, None
        if ir == EBREAK:
            return x, mem, step
        if op == 0x37:
            out = ir & 0xFFFFF000
        elif op == 0x17:
            out = pc + (ir & 0xFFFFF000)
        elif op == 0x6F:
            offset = ((ir >> 31) << 20) | ((ir >> 12 & 255) << 12) | ((ir >> 20 & 1) << 11) | ((ir >> 21 & 1023) << 1)
            out, nxt = pc + 4, pc + _sext(offset, 21)
        elif op == 0x67:
            out, nxt = pc + 4, (a + imm_i) & 0xFFFFFFFE
        elif op == 0x63:
            offset = ((ir >> 31) << 12) | ((ir >> 7 & 1) << 11) | ((ir >> 25 & 63) << 5) | ((ir >> 8 & 15) << 1)
            sa, sb = _sext(a, 32), _sext(b, 32)
            taken = {0: a == b, 1: a != b, 4: sa < sb, 5: sa >= sb, 6: a < b, 7: a >= b}[f3]
            if taken:
                nxt = pc + _sext(offset, 13)
        elif op == 0x03:
            addr = (a + imm_i) & 0xFFFFFFFF
            size = 1 << (f3 & 3)
            assert addr % size == 0 and addr + size <= MEM_BYTES, f"bad load at {addr:#x}"
            out = int.from_bytes(mem[addr:addr + size], "little", signed=f3 < 2)
        elif op == 0x23:
            addr = (a + _sext((f7 << 5) | rd, 12)) & 0xFFFFFFFF
            size = 1 << f3
            assert addr % size == 0 and addr + size <= MEM_BYTES, f"bad store at {addr:#x}"
            mem[addr:addr + size] = (b & ((1 << 8 * size) - 1)).to_bytes(size, "little")
            if trace is not None:
                trace.append(("S", addr, size, b & ((1 << 8 * size) - 1)))
        elif op in (0x13, 0x33):
            v = b if op == 0x33 else imm_i & 0xFFFFFFFF
            alt = ir >> 30 & 1 and (op == 0x33 or f3 == 5)
            sh = v & 31
            out = [a - v if alt else a + v, a << sh, int(_sext(a, 32) < _sext(v, 32)), int(a < v),
                   a ^ v, _sext(a, 32) >> sh if alt else a >> sh, a | v, a & v][f3]
        else:
            raise ValueError(f"illegal instruction {ir:#010x} at {pc:#x}")
        if out is not None and op not in (0x23, 0x63) and rd:
            x[rd] = out & 0xFFFFFFFF
            if trace is not None:
                trace.append(("R", rd, x[rd]))
        pc = nxt
    raise RuntimeError("program did not halt")
