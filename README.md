# RISC-V Pipeline Verification Environment

![riscv-verification technical overview](docs/figure.jpg)

**Job profile: VLSI design verification engineer**

A self-checking environment for a five-stage RV32I processor, built with Verilog and Python on Icarus Verilog.

| Component | File | Role |
|---|---|---|
| Stimulus | `env/generator.py` | Constrained-random programs weighted towards hazards and corner values |
| Reference model | `env/rv32.py` | Instruction-set simulator and assembler |
| Monitor | `tb/tb_top.v` | Logs every register write and store |
| Scoreboard | `run.py` | Compares each effect with the model |
| Assertions | `tb/tb_top.v` | x0 stays zero, flush after redirect, stall holds the PC, no store after halt |
| Coverage | `tb/tb_top.v` | Forwarding paths, load-use stalls, every branch type taken and not taken, opcode groups |

## Results
- 366 random programs, 100,243 instructions, 0 mismatches
- 26 of 26 coverage bins hit at least 50 times; all 37 instructions generated
- Bug injection: 13 of 13 deliberately inserted RTL faults detected

## Run
```bash
python run.py
python run.py --bugs
```

## Limitations
This is not UVM. Coverage is hand-written counters. The reference model and design share an author, so a shared misreading of the specification would not be caught; running the official `riscv-tests` is the next step. Interrupts, CSRs and traps are not implemented.
