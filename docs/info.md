<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

An ISA-level Intel 4004-compatible CPU: it runs all 46 instructions of the 4004, but it is **not pin-accurate or cycle-accurate**. The pins, bus protocol and timing are my own and differ from the original chip.

It consists of a 4-bit accumulator, a carry flag, sixteen 4-bit registers, a 12-bit program counter and a 3-level return stack. **ROM, RAM and I/O are not on the chip.** An external host provides them (the RP2040 on the demo board).

```
         address / request                 ROM byte or I/O nibble
  CPU  ------------------------>  host  ------------------------>  CPU
 (chip)   uo[7:0], uio[4:0]     (RP2040)         ui[7:0]         (chip)
```

### Steps and phases

The chip works in steps of 4 clocks. Each clock of a step is one phase, numbered 0 to 3, and the phase number is on `uio[6:5]`. In every step the pins show one piece of the CPU's request per phase:

| Phase | `uo[7:0]` | `uio[4:0]` |
|---|---|---|
| 0 | `ROM address bits [7:0]` | `{0, ROM address bits [11:8]}` |
| 1 | `I/O address bits [7:0]` | `{I/O write, I/O enable, I/O address bits [10:8]}` |
| 2 | `{I/O selector, write data[3:0]}` | `00000` |
| 3 | `{000, carry, accumulator[3:0]}` | `00000` |

A 1-byte instruction takes 2 steps (8 clock cycles). A 2-byte instruction takes 3 steps (12 clock cycles). The core has 38 output bits per step (ROM address, I/O address, I/O write and enable flags, I/O selector, write data, accumulator and carry), but the tile only has 8 dedicated outputs plus 5 output pins on the bidirectional bus. Therefore I decided the chip should send the request in 4 groups, one per clock, which also gives a slow host 4 clocks to read it and answer.

Note that the I/O selector is the low nibble of the instruction's opcode. It only means something in a step where I/O enable is 1.

### Pins

| Pin | Direction | Meaning |
|---|---|---|
| `ui[7:0]` | in | host data: the ROM byte, or the I/O nibble on `ui[3:0]` for a read |
| `uo[7:0]` | out | bus, as in the table above |
| `uio[4:0]` | out | extra bus bits, as in the table above |
| `uio[6:5]` | out | phase number (0 to 3) |
| `uio[7]` | in | TEST input (the JCN instruction jumps when it reads 0) |

### What the host does

Every step, keep the ROM byte or the read nibble valid on `ui` until the rising clock edge that ends phase 3. Both flags in phase 1 (I/O write, I/O enable) are active high.

- I/O enable = 0 in phase 1: put the ROM byte for the phase-0 address on `ui[7:0]`. The CPU only uses it in fetch steps and in a `FIN` execute step. Ignore the write flag in this case.
- I/O enable = 1, write flag = 1: the CPU is writing. Take the 4-bit data from `uo[3:0]` in phase 2. Phase 2 `uo[7:4]` says which RAM/I/O instruction it is (0 = WRM, 1 = WMP, 2 = WRR, 3 = WPM, 4-7 = WR0-WR3).
- I/O enable = 1, write flag = 0: the CPU is reading. Put the 4-bit value on `ui[3:0]` (`ui[7:4]` is ignored for I/O reads). Phase 2 `uo[7:4]` says which instruction (8 = SBM, 9 = RDM, A = RDR, B = ADM, C-F = RD0-RD3).

Phase 3 shows the accumulator and carry from before the current step's update, so a result appears one step later.

## How to test

Use a slow clock (100 kHz or lower, depending on how fast the host can answer). Hold `rst_n` low for a few clocks, then release it. After that, answer every step as described in "What the host does".

### How to read the results

- A 1-byte instruction takes one **fetch** step and one **execute** step. A 2-byte instruction takes two fetch steps (one per byte) and one execute step.
- In **fetch** steps, phase 0 shows the ROM address of the byte being fetched, and the host answers with that byte.
- In a **`FIN` execute** step, phase 0 shows the ROM address whose byte is loaded into a register pair. Its bits [7:4] are register R0, bits [3:0] are register R1, and bits [11:8] come from the program counter's page. The host must answer with the ROM byte at that address.
- In all **other execute** steps, phase 0 shows the same kind of address, but the CPU does not use the answer, so it can be ignored.
- Phase 3 shows the accumulator and carry as they were **before** the current step's update. So the result of an instruction first appears in phase 3 of the step after it executes, which is the next fetch step.

### Example program

This is one example, not a list of everything the chip can do. The full testbench (`test/test.py`, 67 cocotb tests) covers all 46 instructions. This program uses the accumulator, a register, carry, RAM, a conditional jump and a subroutine call.

Put these bytes in ROM at addresses 0x000 to 0x010, and put `C7` at address 0x020:

```
D9 B0 DA 80 20 00 21 E0 D0 E9 12 0E D1 D1 50 20 F2
```

In assembly:

```
0x000  LDM 9            0x00A  JCN carry, 0x0E
0x001  XCH R0           0x00C  LDM 1      (skipped)
0x002  LDM 10           0x00D  LDM 1      (skipped)
0x003  ADD R0           0x00E  JMS 0x020
0x004  FIM P0, 0x00     0x010  IAC
0x006  SRC P0           0x020  BBL 7
0x007  WRM
0x008  LDM 0
0x009  RDM
```

The host also emulates the RAM. Steps are counted from 1 after reset.

| Step | CPU is | Phase 0 address | I/O | Phase 3: accumulator, carry |
|---|---|---|---|---|
| 1 | fetching LDM 9 (`D9`) | 0x000 | none | 0, 0 |
| 2 | executing LDM 9 | ignored | none | 0, 0 |
| 3 | fetching XCH R0 (`B0`) | 0x001 | none | **9**, 0 (result of LDM 9) |
| 4 | executing XCH R0 | ignored | none | 9, 0 |
| 5 | fetching LDM 10 (`DA`) | 0x002 | none | 0, 0 (XCH swapped R0 = 0 into the accumulator and 9 into R0) |
| 6 | executing LDM 10 | ignored | none | 0, 0 |
| 7 | fetching ADD R0 (`80`) | 0x003 | none | 10, 0 |
| 8 | executing ADD R0 | ignored | none | 10, 0 |
| 9 | fetching FIM, byte 1 (`20`) | 0x004 | none | **3, 1** (10 + 9 = 19: 3 with carry) |
| 10 | fetching FIM, byte 2 (`00`) | 0x005 | none | 3, 1 |
| 11 | executing FIM P0, 0 | ignored | none | 3, 1 |
| 12 | fetching SRC P0 (`21`) | 0x006 | none | 3, 1 |
| 13 | executing SRC P0 | ignored | none | 3, 1 |
| 14 | fetching WRM (`E0`) | 0x007 | none | 3, 1 |
| 15 | executing WRM | ignored | **write**, address 0x000, data 3: host stores 3 | 3, 1 |
| 16 | fetching LDM 0 (`D0`) | 0x008 | none | 3, 1 |
| 17 | executing LDM 0 | ignored | none | 3, 1 |
| 18 | fetching RDM (`E9`) | 0x009 | none | **0**, 1 (result of LDM 0; carry is unchanged) |
| 19 | executing RDM | ignored | **read**, address 0x000: host puts 3 on `ui[3:0]` | 0, 1 |
| 20 | fetching JCN, byte 1 (`12`) | 0x00A | none | **3**, 1 (result of RDM, read back from the host) |
| 21 | fetching JCN, byte 2 (`0E`) | 0x00B | none | 3, 1 |
| 22 | executing JCN (carry is 1, so it jumps) | ignored | none | 3, 1 |
| 23 | fetching JMS, byte 1 (`50`) | **0x00E** (0x00C and 0x00D were skipped) | none | 3, 1 |
| 24 | fetching JMS, byte 2 (`20`) | 0x00F | none | 3, 1 |
| 25 | executing JMS 0x020 | ignored | none | 3, 1 |
| 26 | fetching BBL 7 (`C7`) | **0x020** | none | 3, 1 |
| 27 | executing BBL 7 (returns) | ignored | none | 3, 1 |
| 28 | fetching IAC (`F2`) | **0x010** | none | **7**, 1 (result of BBL 7) |
| 29 | executing IAC | ignored | none | 7, 1 |
| 30 | fetching the next byte | 0x011 | none | **8, 0** (result of IAC) |

In execute steps the phase 0 address is ignored unless the instruction is `FIN` (this example has no `FIN`).

## External hardware

The RP2040 on the Tiny Tapeout demo board acts as ROM, RAM and I/O. The host firmware is not written yet. All pins are 3.3 V logic.