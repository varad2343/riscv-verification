"""Regression: random programs -> RTL simulation -> scoreboard against the reference model -> coverage.

  python run.py            full regression
  python run.py --bugs     inject known RTL bugs and require the environment to catch each one
"""
import argparse
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
sys.path.insert(0, str(ROOT / "env"))
from generator import program  # noqa: E402
from rv32 import assemble, simulate, R, I, SHIFT, LOADS, STORES, BRANCHES  # noqa: E402

MIN_HITS = 50
INSTRUCTION_TARGET = 100_000
# every instruction mnemonic must appear in the generated programs
MNEMONICS = set(R) | set(I) | set(SHIFT) | set(LOADS) | set(STORES) | set(BRANCHES) | {"jal", "jalr", "lui", "auipc"}

# name -> (original RTL text, faulty replacement)
BUGS = {
    "no load-use stall": ("wire load_use = (dx_ir[6:0] == LOAD)", "wire load_use = 0 && (dx_ir[6:0] == LOAD)"),
    "no MEM forward on rs1": ("(xm_we && xm_rd == ex_rs1) ? xm_result :", "0 ? xm_result :"),
    "no MEM forward on rs2": ("(xm_we && xm_rd == ex_rs2) ? xm_result :", "0 ? xm_result :"),
    "no WB forward on rs1": ("(wb_we && wb_rd == ex_rs1) ? mw_value : dx_a", "0 ? mw_value : dx_a"),
    "wrong forward priority": ("(xm_we && xm_rd == ex_rs2) ? xm_result :",
                               "(xm_we && xm_rd == ex_rs2 && !(wb_we && wb_rd == ex_rs2)) ? xm_result :"),
    "no register write-through": (": (wb_we && wb_rd == id_rs1) ? mw_value : regs[id_rs1]", ": regs[id_rs1]"),
    "no branch flush": ("if (redirect || load_use) begin", "if (load_use) begin"),
    "signed compare is unsigned": ("3'b100: cond = ($signed(fwd_a) <  $signed(fwd_b));", "3'b100: cond = (fwd_a < fwd_b);"),
    "sra shifts in zeros": ("3'b101: alu = alt ? sra : fwd_a >> shamt;", "3'b101: alu = fwd_a >> shamt;"),
    "lb not sign extended": ("{{24{shifted[7]}}, shifted[7:0]}", "{24'b0, shifted[7:0]}"),
    "halfword store enable": ("4'b0011 << off", "4'b0001 << off"),
    "wrong link address": ("JAL, JALR:   ex_result = dx_pc + 4;", "JAL, JALR:   ex_result = dx_pc;"),
    "store after halt": ("(xm_ir[6:0] != STORE || stop)", "(xm_ir[6:0] != STORE || halted)"),
}

HALT_PROGRAM = "addi x1, x0, 5\nebreak\nsw x1, 0(x0)\nsw x1, 4(x0)"


def compile_dut(source):
    subprocess.run(["iverilog", "-g2001", "-o", BUILD / "sim.vvp", source, ROOT / "tb" / "tb_top.v"], check=True)


def run_one(source):
    """Return (mismatch description or None, instructions executed, coverage counts)."""
    words = assemble(source)
    expected = []
    _, _, count = simulate(words, trace=expected)
    (BUILD / "prog.hex").write_text("".join(f"{w:08x}\n" for w in words))
    for name in ("trace.txt", "coverage.txt"):
        (BUILD / name).unlink(missing_ok=True)
    try:
        out = subprocess.run(["vvp", "sim.vvp"], cwd=BUILD, check=True, capture_output=True, text=True,
                             timeout=60).stdout
    except subprocess.TimeoutExpired:
        return "simulation hung", count, Counter()
    if "SIM OK" not in out:
        return out.strip().splitlines()[0], count, Counter()
    actual = []
    for line in (BUILD / "trace.txt").read_text().splitlines():
        kind, *f = line.split()
        if "x" in "".join(f[1:]):
            return f"unknown value on the bus: {line}", count, Counter()
        if kind == "R":
            actual.append(("R", int(f[0]), int(f[1], 16)))
        else:
            addr, data, enable = int(f[0], 16), int(f[1], 16), int(f[2], 2)
            size = bin(enable).count("1")
            actual.append(("S", addr, size, data >> 8 * (addr & 3) & ((1 << 8 * size) - 1)))
    # a store (MEM stage) can be logged before the older register write (WB stage), so compare per stream
    for kind in "RS":
        a = [e for e in actual if e[0] == kind]
        e = [e for e in expected if e[0] == kind]
        for n, (got, want) in enumerate(zip(a, e)):
            if got != want:
                return f"{kind} effect {n}: RTL {got} model {want}", count, Counter()
        if len(a) != len(e):
            return f"{kind}: RTL produced {len(a)} effects, model {len(e)}", count, Counter()
    lines = (BUILD / "coverage.txt").read_text().splitlines()
    return None, count, {k: int(v) for k, v in (line.split() for line in lines)}


def regression(first_seed):
    compile_dut(ROOT / "dut" / "cpu.v")
    total, seed, coverage, used = 0, first_seed, Counter(), set()
    while total < INSTRUCTION_TARGET:
        source = program(seed)
        used |= MNEMONICS & {token for token in source.split()}
        error, count, cov = run_one(source)
        if error:
            sys.exit(f"FAILED seed {seed}: {error}")
        total += count
        for name, hits in cov.items():
            coverage[name] += hits
        seed += 1
    error = run_one(HALT_PROGRAM)[0]
    if error:
        sys.exit(f"FAILED halt test: {error}")
    report = [f"{n:32s} {h:7d} {'ok' if h >= MIN_HITS else 'HOLE'}" for n, h in sorted(coverage.items())]
    (BUILD / "coverage_report.txt").write_text("\n".join(report) + "\n")
    print("\n".join(report))
    holes = [n for n, h in coverage.items() if h < MIN_HITS]
    missing = MNEMONICS - used
    if holes or missing:
        sys.exit(f"FAILED coverage: holes {holes}, missing instructions {sorted(missing)}")
    print(f"ALL TESTS PASSED: {seed - first_seed} programs, {total} instructions, 0 mismatches, "
          f"{len(coverage)}/{len(coverage)} coverage bins >= {MIN_HITS} hits")


def bug_campaign():
    original = (ROOT / "dut" / "cpu.v").read_text()
    escaped = []
    for name, (old, new) in BUGS.items():
        assert original.count(old) == 1, f"bug '{name}' does not apply exactly once"
        mutant = BUILD / "mutant.v"
        mutant.write_text(original.replace(old, new))
        compile_dut(mutant)
        caught = None
        for n, source in enumerate([HALT_PROGRAM] + [program(s) for s in range(30)]):
            if run_one(source)[0]:
                caught = n + 1
                break
        print(f"{name:28s} {'caught by test ' + str(caught) if caught else 'ESCAPED'}")
        if not caught:
            escaped.append(name)
    if escaped:
        sys.exit(f"FAILED: undetected bugs {escaped}")
    print(f"ALL TESTS PASSED: {len(BUGS)}/{len(BUGS)} injected bugs detected")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bugs", action="store_true")
    parser.add_argument("--seed", type=int, default=1000, help="first random seed")
    args = parser.parse_args()
    BUILD.mkdir(exist_ok=True)
    bug_campaign() if args.bugs else regression(args.seed)
