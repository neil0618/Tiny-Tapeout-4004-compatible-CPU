# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

class RamIo:
    """Fake RAM and I/O chips (4002 style), played by the test."""

    def __init__(self):
        self.ram = {}         # main memory characters: (bank, src address) -> nibble
        self.status = {}      # status characters: (bank, chip*4+register, 0..3) -> nibble
        self.rom_ports = {}   # ROM I/O ports: chip number -> nibble (WRR writes, RDR reads)
        self.ram_ports = {}   # RAM output ports: (bank, chip) -> nibble (WMP writes)
        self.wpm = []         # nibbles written by WPM

    def write(self, addr, sel, data):
        bank, src = addr >> 8, addr & 0xFF
        if sel == 0:
            self.ram[(bank, src)] = data                  # WRM
        elif sel == 1:
            self.ram_ports[(bank, src >> 6)] = data       # WMP
        elif sel == 2:
            self.rom_ports[src >> 4] = data               # WRR
        elif sel == 3:
            self.wpm.append(data)                         # WPM
        elif 4 <= sel <= 7:
            self.status[(bank, src >> 4, sel - 4)] = data  # WR0-WR3

    def read(self, addr, sel):
        bank, src = addr >> 8, addr & 0xFF
        if sel in (8, 9, 0xB):                            # SBM, RDM, ADM
            return self.ram.get((bank, src), 0)
        if sel == 0xA:                                    # RDR
            return self.rom_ports.get(src >> 4, 0)
        return self.status.get((bank, src >> 4, sel - 12), 0)  # RD0-RD3

async def reset(dut):
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0x80      # bit 7 is the TEST pin; 1 = not asserted
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1          # released right after a rising edge, so we are in phase 0

async def step(dut, rom, io_in=0, io=None):
    """One CPU step = 4 clocks. Returns (rom_addr, io_en, acc, cy)."""
    await FallingEdge(dut.clk)   # phase 0: ROM address
    rom_addr = ((int(dut.uio_out.value) & 0x0F) << 8) | int(dut.uo_out.value)

    await FallingEdge(dut.clk)   # phase 1: io flags, I/O address
    io_en = int(dut.uio_out.value[3])    # read bit 3 only: other bits can be X after reset
    if io_en:
        io_wr = int(dut.uio_out.value[4])
        io_addr = ((int(dut.uio_out.value) & 0x07) << 8) | int(dut.uo_out.value)
    else:
        dut.ui_in.value = rom[rom_addr]  # a ROM byte for the CPU

    await FallingEdge(dut.clk)   # phase 2: io_sel and io_wdata
    if io_en:
        uo = int(dut.uo_out.value)
        io_sel, io_wdata = uo >> 4, uo & 0x0F
        if io is None:
            dut.ui_in.value = io_in & 0x0F
        elif io_wr:
            io.write(io_addr, io_sel, io_wdata)
        else:
            dut.ui_in.value = io.read(io_addr, io_sel)

    await FallingEdge(dut.clk)   # phase 3: acc and carry
    uo = int(dut.uo_out.value)
    return rom_addr, io_en, uo & 0x0F, (uo >> 4) & 1

async def run(dut, rom, steps=40, io_in=0, test_n=1, clock=True, io=None):
    """Reset the chip, run a fixed number of steps, return the final (acc, cy)."""
    if clock:
        cocotb.start_soon(Clock(dut.clk, 10, unit="us").start())
    await reset(dut)
    dut.uio_in.value = test_n << 7   # TEST pin level (1 = not asserted)
    for _ in range(steps):
        _, _, acc, cy = await step(dut, rom, io_in, io)
    return acc, cy

def load(program):
    """Make a 4096-byte ROM that starts with the given list of bytes."""
    rom = bytearray(4096)
    rom[0:len(program)] = bytes(program)
    return rom

def put(rom, addr, program):
    """Write a list of bytes into the ROM starting at a given address."""
    rom[addr:addr + len(program)] = bytes(program)

def halt(addr):
    """JUN to itself: the chip spins here forever, so acc stays put."""
    return [0x40 | (addr >> 8), addr & 0xFF]



@cocotb.test()
async def test_ldm(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="us").start())
    rom = bytearray(4096)
    rom[0] = 0xD5                         # LDM 5
    await reset(dut)
    await step(dut, rom)                  # step 1: fetch 0xD5
    await step(dut, rom)                  # step 2: execute LDM 5
    _, _, acc, cy = await step(dut, rom)  # step 3: phase 3 now shows the result
    assert acc == 5
    assert cy == 0

@cocotb.test()
async def test_xch(dut):
    # LDM 7, XCH R3, LDM 0, XCH R3: acc goes 7 -> 0 -> back to 7 via R3
    rom = load([0xD7, 0xB3, 0xD0, 0xB3])
    acc, cy = await run(dut, rom)
    assert acc == 7

@cocotb.test()
async def test_inc(dut):
    # INC R5 three times, then LD R5: R5 starts at 0 after reset, so acc = 3
    rom = load([0x65, 0x65, 0x65, 0xA5])
    acc, cy = await run(dut, rom)
    assert acc == 3

@cocotb.test()
async def test_inc_wrap_keeps_carry(dut):
    # LDM 15, XCH R5 (R5=15), LDM 9, STC (carry=1), INC R5 (wraps to 0), LD R5
    rom = load([0xDF, 0xB5, 0xD9, 0xFA, 0x65, 0xA5])
    acc, cy = await run(dut, rom)
    assert acc == 0   # R5 wrapped from 15 to 0 (acc was 9 before, so this proves LD worked)
    assert cy == 1    # INC must not touch the carry

@cocotb.test()
async def test_jun(dut):
    rom = load([0x40, 0x10])                # 0x000: JUN 0x010
    put(rom, 0x002, [0xD1] + halt(0x003))   # skipped path: LDM 1, spin
    put(rom, 0x010, [0xD7] + halt(0x011))   # target: LDM 7, spin
    acc, cy = await run(dut, rom)
    assert acc == 7

@cocotb.test()
async def test_jms_bbl(dut):
    rom = load([0x50, 0x20])                # 0x000: JMS 0x020
    put(rom, 0x002, [0xF2] + halt(0x003))   # return lands here: IAC, spin
    put(rom, 0x020, [0xC5])                 # subroutine: BBL 5 (return with acc=5)
    acc, cy = await run(dut, rom)
    assert acc == 6                         # 5 from BBL, +1 from IAC after returning

@cocotb.test()
async def test_jms_nested(dut):
    rom = load([0x50, 0x10])                           # main: JMS A
    put(rom, 0x002, [0xA1] + halt(0x003))              # after all returns: LD R1, spin
    put(rom, 0x010, [0x50, 0x20, 0x61, 0xC0])          # A: JMS B, INC R1, BBL 0
    put(rom, 0x020, [0x50, 0x30, 0x61, 0xC0])          # B: JMS C, INC R1, BBL 0
    put(rom, 0x030, [0x61, 0xC0])                      # C: INC R1, BBL 0
    acc, cy = await run(dut, rom)
    assert acc == 3                         # R1 was incremented once by each of C, B, A

@cocotb.test()
async def test_jcn_taken(dut):
    rom = load([0x14, 0x10])                # JCN "acc is zero" -> 0x010 (acc is 0 after reset)
    put(rom, 0x002, [0xD1] + halt(0x003))   # skipped path
    put(rom, 0x010, [0xD7] + halt(0x011))   # target
    acc, cy = await run(dut, rom)
    assert acc == 7

@cocotb.test()
async def test_jcn_not_taken(dut):
    rom = load([0xD3, 0x14, 0x20])          # LDM 3, JCN "acc is zero" -> 0x020 (acc is 3, no jump)
    put(rom, 0x003, [0xD7] + halt(0x004))   # fall-through path: LDM 7, spin
    put(rom, 0x020, [0xD1] + halt(0x021))   # wrong path
    acc, cy = await run(dut, rom)
    assert acc == 7

@cocotb.test()
async def test_isz_loop(dut):
    rom = load([0xDC, 0xB0])                # LDM 12, XCH R0 (R0 = 12)
    put(rom, 0x002, [0x61, 0x70, 0x02])     # loop: INC R1, ISZ R0 -> back to 0x002
    put(rom, 0x005, [0xA1] + halt(0x006))   # after loop: LD R1, spin
    acc, cy = await run(dut, rom)
    assert acc == 4                         # R0 goes 12->13->14->15->0, so 4 passes

@cocotb.test()
async def test_jcn_carry(dut):
    rom = load([0xFA, 0x12, 0x10])          # STC, JCN "carry is set" -> 0x010
    put(rom, 0x003, [0xD1] + halt(0x004))   # wrong path
    put(rom, 0x010, [0xD7] + halt(0x011))   # target
    acc, cy = await run(dut, rom)
    assert acc == 7

@cocotb.test()
async def test_jcn_inverted(dut):
    rom = load([0xD3, 0x1C, 0x10])          # LDM 3, JCN "acc is NOT zero" -> 0x010
    put(rom, 0x003, [0xD1] + halt(0x004))   # wrong path
    put(rom, 0x010, [0xD7] + halt(0x011))   # target
    acc, cy = await run(dut, rom)
    assert acc == 7

@cocotb.test()
async def test_jcn_test_pin_low(dut):
    rom = load([0x11, 0x10])                # JCN "TEST pin is 0" -> 0x010
    put(rom, 0x002, [0xD1] + halt(0x003))   # wrong path
    put(rom, 0x010, [0xD7] + halt(0x011))   # target
    acc, cy = await run(dut, rom, test_n=0)
    assert acc == 7

@cocotb.test()
async def test_jcn_test_pin_high(dut):
    rom = load([0x11, 0x10])                # same program, but the pin is 1: no jump
    put(rom, 0x002, [0xD7] + halt(0x003))   # fall-through path
    put(rom, 0x010, [0xD1] + halt(0x011))   # wrong path
    acc, cy = await run(dut, rom, test_n=1)
    assert acc == 7

@cocotb.test()
async def test_jin(dut):
    rom = load([0x20, 0x20, 0x31])          # FIM R0R1 = 0x20, JIN R0R1
    put(rom, 0x003, [0xD1] + halt(0x004))   # wrong path
    put(rom, 0x020, [0xD7] + halt(0x021))   # target (low byte comes from R0R1)
    acc, cy = await run(dut, rom)
    assert acc == 7

@cocotb.test()
async def test_fin_high_nibble(dut):
    rom = load([0x20, 0x40, 0x32, 0xA2])    # FIM R0R1 = 0x40, FIN R2R3, LD R2
    put(rom, 0x004, halt(0x004))
    rom[0x040] = 0xA5                       # the data byte FIN should fetch
    acc, cy = await run(dut, rom)
    assert acc == 0xA

@cocotb.test()
async def test_fin_low_nibble(dut):
    rom = load([0x20, 0x40, 0x32, 0xA3])    # FIM R0R1 = 0x40, FIN R2R3, LD R3
    put(rom, 0x004, halt(0x004))
    rom[0x040] = 0xA5
    acc, cy = await run(dut, rom)
    assert acc == 0x5

@cocotb.test()
async def test_add(dut):
    rom = load([0xD5, 0xB1, 0xD3, 0x81])    # R1 = 5, acc = 3, ADD R1
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (8, 0)

@cocotb.test()
async def test_add_carry_out(dut):
    rom = load([0xD9, 0xB1, 0xD9, 0x81])    # R1 = 9, acc = 9, ADD R1: 18 = 2 with carry
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (2, 1)

@cocotb.test()
async def test_add_carry_in(dut):
    rom = load([0xD2, 0xB1, 0xFA, 0xD3, 0x81])  # R1 = 2, STC, acc = 3, ADD R1: 3+2+1 = 6
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (6, 0)

@cocotb.test()
async def test_sub_no_borrow(dut):
    rom = load([0xD3, 0xB1, 0xD5, 0x91])    # R1 = 3, acc = 5, SUB R1: 5-3 = 2, carry 1 = no borrow
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (2, 1)

@cocotb.test()
async def test_sub_borrow(dut):
    rom = load([0xD5, 0xB1, 0xD3, 0x91])    # R1 = 5, acc = 3, SUB R1: 3-5 = -2 = 14, carry 0 = borrow
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (14, 0)

@cocotb.test()
async def test_iac_wrap(dut):
    rom = load([0xDF, 0xF2])                # LDM 15, IAC: wraps to 0 with carry
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (0, 1)

@cocotb.test()
async def test_dac_borrow(dut):
    rom = load([0xD0, 0xF8])                # LDM 0, DAC: wraps to 15, carry 0 = borrow
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (15, 0)

@cocotb.test()
async def test_cma(dut):
    rom = load([0xD5, 0xF4])                # LDM 5 (0101), CMA: 1010
    acc, cy = await run(dut, rom)
    assert acc == 0xA

@cocotb.test()
async def test_ral(dut):
    rom = load([0xD5, 0xFA, 0xF5])          # LDM 5 (0101), STC, RAL: acc 1011, carry gets old top bit (0)
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (0xB, 0)

@cocotb.test()
async def test_rar(dut):
    rom = load([0xD5, 0xFA, 0xF6])          # LDM 5 (0101), STC, RAR: acc 1010, carry gets old bottom bit (1)
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (0xA, 1)

@cocotb.test()
async def test_tcc(dut):
    rom = load([0xFA, 0xF7])                # STC, TCC: acc = 1, carry cleared
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (1, 0)

@cocotb.test()
async def test_tcs(dut):
    rom = load([0xFA, 0xF9])                # STC, TCS: acc = 10, carry cleared
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (10, 0)

@cocotb.test()
async def test_clb(dut):
    rom = load([0xFA, 0xD7, 0xF0])          # STC, LDM 7, CLB: both cleared
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (0, 0)

@cocotb.test()
async def test_cmc(dut):
    rom = load([0xF3])                      # CMC with carry 0: carry becomes 1
    acc, cy = await run(dut, rom)
    assert cy == 1

@cocotb.test()
async def test_daa_bcd_add(dut):
    rom = load([0xD5, 0xB1, 0xD8, 0x81, 0xFB])  # 8 + 5 = 13 (0xD), DAA fixes it to BCD 13: acc 3, carry 1
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (3, 1)

@cocotb.test()
async def test_kbp_one_hot(dut):
    rom = load([0xD4, 0xFC])                # LDM 4 (0100), KBP: -> 3
    acc, cy = await run(dut, rom)
    assert acc == 3

@cocotb.test()
async def test_kbp_invalid(dut):
    rom = load([0xD6, 0xFC])                # LDM 6 (two bits set), KBP: -> 15 (error code)
    acc, cy = await run(dut, rom)
    assert acc == 15

@cocotb.test()
async def test_tcs_no_carry(dut):
    rom = load([0xF9])                      # TCS with carry 0: acc = 9
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (9, 0)

@cocotb.test()
async def test_clc(dut):
    rom = load([0xFA, 0xF1])                # STC, CLC: carry cleared
    acc, cy = await run(dut, rom)
    assert cy == 0

@cocotb.test()
async def test_daa_no_adjust(dut):
    rom = load([0xD9, 0xFB])                # acc = 9 is a valid BCD digit: DAA does nothing
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (9, 0)

@cocotb.test()
async def test_daa_ten(dut):
    rom = load([0xDA, 0xFB])                # acc = 10 is not a BCD digit: +6 = 16 -> acc 0, carry 1
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (0, 1)

@cocotb.test()
async def test_daa_carry_in(dut):
    rom = load([0xD1, 0xFA, 0xFB])          # acc = 1, carry set: DAA adds 6 -> 7, carry stays 1
    acc, cy = await run(dut, rom)
    assert (acc, cy) == (7, 1)

@cocotb.test()
async def test_kbp_table(dut):
    # KBP maps a one-hot input to its bit position (1-4), 0 to 0, and anything else to 15
    first = True
    for value, expected in [(0, 0), (1, 1), (2, 2), (4, 3), (8, 4), (3, 15), (6, 15), (15, 15)]:
        acc, cy = await run(dut, load([0xD0 | value, 0xFC]), clock=first)
        first = False
        assert acc == expected, f"KBP of {value} gave {acc}, expected {expected}"

SRC_35 = [0x20, 0x35, 0x21]     # FIM R0R1 = 0x35, SRC R0R1: RAM address 0x35 (chip 0, register 3, character 5)

@cocotb.test()
async def test_wrm_rdm(dut):
    io = RamIo()
    rom = load(SRC_35 + [0xD9, 0xE0, 0xD0, 0xE9])   # LDM 9, WRM, LDM 0, RDM
    acc, cy = await run(dut, rom, io=io)
    assert io.ram[(0, 0x35)] == 9           # WRM wrote 9 to the right address
    assert acc == 9                         # RDM read it back

@cocotb.test()
async def test_dcl_selects_bank(dut):
    io = RamIo()
    rom = load([0xD5, 0xFD] + SRC_35 + [0xD7, 0xE0])  # LDM 5, DCL, SRC, LDM 7, WRM
    await run(dut, rom, io=io)
    assert io.ram == {(5, 0x35): 7}         # written in bank 5 and nowhere else

@cocotb.test()
async def test_status_characters(dut):
    io = RamIo()
    rom = load(SRC_35 + [0xD3, 0xE6, 0xD0, 0xEE])   # LDM 3, WR2, LDM 0, RD2
    acc, cy = await run(dut, rom, io=io)
    assert io.status == {(0, 0x3, 2): 3}    # status character 2 of chip 0, register 3
    assert acc == 3

@cocotb.test()
async def test_status_characters_all_four(dut):
    io = RamIo()
    rom = load(SRC_35 + [0xD1, 0xE4, 0xD2, 0xE5, 0xD3, 0xE6, 0xD4, 0xE7,   # WR0..WR3 = 1..4
                         0xD0, 0xEC, 0xB1, 0xD0, 0xED, 0xB2, 0xD0, 0xEE, 0xB3, 0xD0, 0xEF,  # RD0..RD3
                         0x81, 0x82, 0x83])  # acc = RD3 + R1 + R2 + R3 = 4 + 1 + 2 + 3
    acc, cy = await run(dut, rom, steps=80, io=io)   # long program: needs more than 40 steps
    assert io.status == {(0, 3, 0): 1, (0, 3, 1): 2, (0, 3, 2): 3, (0, 3, 3): 4}
    assert acc == 10

@cocotb.test()
async def test_adm(dut):
    io = RamIo()
    io.ram[(0, 0x35)] = 5
    rom = load(SRC_35 + [0xD4, 0xEB])       # LDM 4, ADM: 4 + 5 = 9
    acc, cy = await run(dut, rom, io=io)
    assert (acc, cy) == (9, 0)

@cocotb.test()
async def test_adm_carry_in(dut):
    io = RamIo()
    io.ram[(0, 0x35)] = 5
    rom = load(SRC_35 + [0xFA, 0xD4, 0xEB]) # STC, LDM 4, ADM: 4 + 5 + 1 = 10
    acc, cy = await run(dut, rom, io=io)
    assert (acc, cy) == (10, 0)

@cocotb.test()
async def test_sbm(dut):
    io = RamIo()
    io.ram[(0, 0x35)] = 3
    rom = load(SRC_35 + [0xD5, 0xE8])       # LDM 5, SBM: 5 - 3 = 2, carry 1 = no borrow
    acc, cy = await run(dut, rom, io=io)
    assert (acc, cy) == (2, 1)

@cocotb.test()
async def test_rom_port(dut):
    io = RamIo()
    rom = load([0x20, 0x30, 0x21, 0xD6, 0xE2, 0xD0, 0xEA])  # SRC chip 3, LDM 6, WRR, LDM 0, RDR
    acc, cy = await run(dut, rom, io=io)
    assert io.rom_ports == {3: 6}
    assert acc == 6

@cocotb.test()
async def test_ram_port_and_wpm(dut):
    io = RamIo()
    rom = load([0x20, 0x80, 0x21, 0xD4, 0xE1, 0xD9, 0xE3])  # SRC chip 2, LDM 4, WMP, LDM 9, WPM
    await run(dut, rom, io=io)
    assert io.ram_ports == {(0, 2): 4}
    assert io.wpm == [9]

@cocotb.test()
async def test_two_wpm_in_a_row(dut):
    # The manual says WPM must come in pairs. The core just sends one nibble per WPM; pairing is the host's job.
    io = RamIo()
    rom = load([0x20, 0x80, 0x21, 0xD9, 0xE3, 0xD5, 0xE3])    # SRC chip 2, LDM 9, WPM, LDM 5, WPM
    await run(dut, rom, io=io)
    assert io.wpm == [9, 5]


# ----------------------------------------------------------------------------
# Mini assembler for the manual's listing style, plus programs from the manual
# ----------------------------------------------------------------------------

FIXED = {"NOP": 0x00, "WRM": 0xE0, "WMP": 0xE1, "WRR": 0xE2, "WPM": 0xE3, "WR0": 0xE4, "WR1": 0xE5,
         "WR2": 0xE6, "WR3": 0xE7, "SBM": 0xE8, "RDM": 0xE9, "RDR": 0xEA, "ADM": 0xEB,
         "RD0": 0xEC, "RD1": 0xED, "RD2": 0xEE, "RD3": 0xEF, "CLB": 0xF0, "CLC": 0xF1,
         "IAC": 0xF2, "CMC": 0xF3, "CMA": 0xF4, "RAL": 0xF5, "RAR": 0xF6, "TCC": 0xF7,
         "DAC": 0xF8, "TCS": 0xF9, "STC": 0xFA, "DAA": 0xFB, "KBP": 0xFC, "DCL": 0xFD}
WITH_REG = {"INC": 0x60, "ADD": 0x80, "SUB": 0x90, "LD": 0xA0, "XCH": 0xB0, "LDM": 0xD0, "BBL": 0xC0}
WITH_PAIR = {"SRC": 0x21, "FIN": 0x30, "JIN": 0x31}

def assemble(source):
    """Assemble a listing written like the manual's (ORG, labels ending in a comma). Returns a ROM."""
    lines = []                                    # (address, mnemonic, operands)
    labels = {}
    addr = 0
    for text in source.splitlines():
        text = text.split("/")[0].strip()         # comments start with "/"
        if not text:
            continue
        if "," in text.split()[0]:                # a label like "L1,"
            label, text = text.split(",", 1)
            labels[label.strip()] = addr
            text = text.strip()
            if not text:
                continue
        words = text.split()
        mnemonic, operands = words[0].upper(), words[1:]
        if mnemonic == "ORG":
            addr = int(operands[0], 0)
            continue
        lines.append((addr, mnemonic, operands))
        addr += 2 if mnemonic in ("FIM", "JCN", "ISZ", "JUN", "JMS") else 1

    def value(word):                              # a number or a label
        return labels[word] if word in labels else int(word, 0)

    rom = bytearray(4096)
    used = set()
    for addr, mnemonic, ops in lines:
        if mnemonic in FIXED:
            code = [FIXED[mnemonic]]
        elif mnemonic in WITH_REG:
            code = [WITH_REG[mnemonic] | value(ops[0])]
        elif mnemonic in WITH_PAIR:
            code = [WITH_PAIR[mnemonic] | (int(ops[0][:-1]) << 1)]   # "2P" = register pair 2
        elif mnemonic == "FIM":
            code = [0x20 | (int(ops[0][:-1]) << 1), value(ops[1]) & 0xFF]
        elif mnemonic == "JCN":
            code = [0x10 | value(ops[0]), value(ops[1]) & 0xFF]
        elif mnemonic == "ISZ":
            code = [0x70 | value(ops[0]), value(ops[1]) & 0xFF]
        elif mnemonic in ("JUN", "JMS"):
            target = value(ops[0])
            code = [(0x40 if mnemonic == "JUN" else 0x50) | (target >> 8), target & 0xFF]
        elif mnemonic == "DB":                    # one raw data byte
            code = [value(ops[0]) & 0xFF]
        else:
            raise ValueError(f"unknown mnemonic {mnemonic}")
        for a in range(addr, addr + len(code)):
            if a in used:
                raise ValueError(f"two instructions overlap at {a:#x}")
            used.add(a)
        rom[addr:addr + len(code)] = bytes(code)
    return rom

@cocotb.test()
async def test_manual_4_1_page_boundary(dut):
    # Manual 4.1 / 3.7.3: a JCN in the last two bytes of a page jumps to the NEXT page
    rom = assemble("""
        ORG 0
        JUN START
        ORG 0xC8
    WRONG, LDM 1                / page 0 target: wrong
    S1,    JUN S1
        ORG 0xFD
    START, LDM 5                / acc is not zero
           JCN 12 WRONG         / at 0xFE-0xFF: jump if acc is not zero, target low byte 0xC8
        ORG 0x1C8
           LDM 7                / page 1 target: right
    S2,    JUN S2
    """)
    acc, cy = await run(dut, rom)
    assert acc == 7

@cocotb.test()
async def test_manual_3_jin_at_page_end(dut):
    # Manual 3.7.2: JIN in the last location of a page lands on the next page (0x115, not 0x015)
    rom = assemble("""
        ORG 0
        FIM 0P 0x15
        JUN GO
        ORG 0x15
        LDM 1                   / wrong: same page
    S1, JUN S1
        ORG 0xFF
    GO, JIN 0P                  / the JIN sits at 0xFF
        ORG 0x115
        LDM 7                   / right: next page
    S2, JUN S2
    """)
    # FIM at 0, JUN at 2 -> GO; but GO is reached through JUN (target 0x0FF)
    acc, cy = await run(dut, rom)
    assert acc == 7

@cocotb.test()
async def test_manual_3_isz_at_page_end(dut):
    # Manual 3.7.4: ISZ in the last two bytes of a page, result non-zero: target on the NEXT page
    rom = assemble("""
        ORG 0
        JUN START
        ORG 0x3FC
    START, LDM 1
        XCH 3                   / R3 = 1, so ISZ makes it 2 (not zero): jump
        ORG 0x3FE
        ISZ 3 0x11              / at 0x3FE-0x3FF: target low byte 0x11
        ORG 0x011
        LDM 1                   / wrong: page 0
    S1, JUN S1
        ORG 0x411
        LDM 7                   / right: page 4
    S2, JUN S2
    """)
    acc, cy = await run(dut, rom)
    assert acc == 7

@cocotb.test()
async def test_manual_3_fin_at_page_end(dut):
    # Manual 3.3.2: FIN in the last location of a page reads from the NEXT page (0x13C, not 0x03C)
    rom = assemble("""
        ORG 0
        FIM 0P 0x3C
        JUN GO
        ORG 0x3C
        DB 0x11                 / wrong page: 0x11
        ORG 0xFF
    GO, FIN 7P                  / the FIN sits at 0xFF
        LD 14                   / R14 = high nibble of the fetched byte
    S1, JUN S1
        ORG 0x13C
        DB 0x62                 / right page: 0x62, so R14 = 6
    """)
    acc, cy = await run(dut, rom)
    assert acc == 6

@cocotb.test()
async def test_manual_4_2_subroutine_called_from_two_places(dut):
    # Manual 4.2: subroutine IN adds 1 to the 8-bit number in R0 R1; called from 0x3C0 and 0x401
    source = """
        ORG 0
        JUN MAIN
        ORG 0x3BE
    MAIN, FIM 0P 0x2F           / R0 R1 = 0x2F
        ORG 0x3C0
        JMS IN                  / first call: 0x2F -> 0x30 (carry into R0)
        ORG 0x3C2
        JUN SECOND
        ORG 0x401
    SECOND, JMS IN              / second call: 0x30 -> 0x31 (no carry)
        ORG 0x403
        LD 0                    / acc = R0
    S1, JUN S1
        ORG 0x500
    IN, XCH 1
        IAC
        XCH 1
        JCN 10 NC               / jump if carry = 0
        INC 0
    NC, BBL 0
    """
    rom = assemble(source)
    acc, cy = await run(dut, rom, steps=100)
    assert acc == 3                                   # R0 = 3
    rom = assemble(source.replace("LD 0 ", "LD 1 "))   # same program, now read R1
    acc, cy = await run(dut, rom, steps=100, clock=False)
    assert acc == 1                                   # R1 = 1 (0x31)



@cocotb.test()
async def test_manual_4_3_branch_table(dut):
    # Manual 4.3: the accumulator holds 0000/0001/0010/0100/1000 -> routine 0..4, anything else -> error
    source = """
        ORG 0
        LDM VALUE
        JUN ST
        ORG 0x10
    ST, KBP                     / convert accumulator to branch table index
        IAC                     / if 1111 (error) this makes it 0
        JCN 4 ERR               / jump if IAC produced zero
        DAC                     / OK, restore accumulator
        FIM 0P BTL              / R0 R1 = address of the branch table
        CLC
        ADD 1                   / add the index to the table address
        XCH 1
        JCN 10 NC               / jump if no carry
        INC 0
    NC, FIN 0P                  / R0 R1 = address of the routine
        JIN 0P                  / jump to it
    BTL, DB RT0
        DB RT1
        DB RT2
        DB RT3
        DB RT4
    ERR, LDM 9
    SE, JUN SE
        ORG 0x40
    RT0, LDM 10
    S0, JUN S0
        ORG 0x48
    RT1, LDM 11
    S1, JUN S1
        ORG 0x50
    RT2, LDM 12
    S2, JUN S2
        ORG 0x58
    RT3, LDM 13
    S3, JUN S3
        ORG 0x60
    RT4, LDM 14
    S4, JUN S4
    """
    first = True
    for value, expected in [(0, 10), (1, 11), (2, 12), (4, 13), (8, 14), (3, 9), (6, 9), (15, 9)]:
        rom = assemble(source.replace("VALUE", str(value)))
        acc, cy = await run(dut, rom, steps=100, clock=first)
        first = False
        assert acc == expected, f"accumulator {value:04b}: got {acc}, expected {expected}"

def logic_source(extra, get_bit="        LDM 0\n"):
    """Manual 4.4: bit-by-bit logic subroutine. R0 and R1 in, result in R0.
    The AND listing in the manual has no LDM 0 before the second XCH 1, the OR and XOR listings do."""
    return f"""
        ORG 0
        FIM 0P VALUE
        JMS SUB
        LD 0
    S0, JUN S0
        ORG 0x100
    SUB, FIM 1P 11              / R2 = 0, R3 = 11 (counts four bits)
    L1, LDM 0
        XCH 0
        RAL
        XCH 0
        INC 3
        XCH 3
        JCN 4 L2                / done when R3 wraps to 0
        XCH 3
        RAR
        XCH 2
{get_bit}        XCH 1
        RAL
        XCH 1
        RAR
        ADD 2
{extra}
    L2, BBL 0
    """

AND_TAIL = "        JUN L1"
OR_TAIL = "        JCN 2 L1\n        RAL\n        JUN L1"
XOR_TAIL = "        RAL\n        JUN L1"

@cocotb.test()
async def test_manual_4_4_logic_operations(dut):
    # The first pair of each operation is the manual's own example
    cases = [("AND", logic_source(AND_TAIL, get_bit=""), lambda a, b: a & b,
              [(0b1110, 0b0011), (0xF, 0xF), (0xA, 0x5), (0xC, 0xA)]),
             ("OR", logic_source(OR_TAIL), lambda a, b: a | b,
              [(0b0100, 0b0011), (0x0, 0x0), (0xA, 0x5), (0x8, 0x1)]),
             ("XOR", logic_source(XOR_TAIL), lambda a, b: a ^ b,
              [(0b0011, 0b0010), (0xF, 0xF), (0xA, 0x5), (0xC, 0xA)])]
    first = True
    for name, source, python_op, pairs in cases:
        for a, b in pairs:
            rom = assemble(source.replace("VALUE", str((a << 4) | b)))
            acc, cy = await run(dut, rom, steps=250, clock=first)
            first = False
            assert acc == python_op(a, b), f"{name} {a:04b} {b:04b}: got {acc:04b}, expected {python_op(a, b):04b}"



# The manual's 16-digit routines (4.5 to 4.8). Numbers sit in RAM chip 0, registers 0 and 1,
# least significant digit first. "DAA_LINE" is empty for the hex routine and DAA for the decimal one.
ADD_ROUTINE = """
        ORG 0
        JMS AD
    S0, JUN S0
        ORG 0x100
    AD, FIM 2P 0                / R4 R5 = RAM register 0, character 0
        FIM 3P 16               / R6 R7 = RAM register 1, character 0
        CLB
        XCH 8                   / digit counter = 0
    AD1, SRC 2P                 / select RAM register 0
        RDM                     / read digit
        SRC 3P                  / select RAM register 1
        ADM                     / add digit and carry
DAA_LINE
        WRM                     / write result to register 1
        INC 5
        INC 7
        ISZ 8 AD1               / until 16 digits are done
    OVR, BBL 0
"""

SUB_ROUTINE = """
        ORG 0
        JMS SB
    S0, JUN S0
        ORG 0x100
    SB, FIM 2P 0
        FIM 3P 16
        CLB
        XCH 8
        STC                     / carry = 1
    SB1, CMC                    / complement carry
        SRC 2P
        RDM                     / digit of the minuend
        SRC 3P
        SBM                     / subtract digit and borrow
        WRM                     / write result to register 1
        INC 5
        INC 7
        ISZ 8 SB1
    OV, BBL 0
"""

DECIMAL_SUB_ROUTINE = """
        ORG 0
        JMS SD
    S0, JUN S0
        ORG 0x100
    SD, FIM 2P 0
        FIM 3P 16
        CLB
        XCH 8
        STC                     / carry = 1
    SD1, TCS                    / accumulator = 9 or 10
        SRC 3P
        SBM                     / 9's or 10's complement of the subtrahend digit
        CLC
        SRC 2P
        ADM                     / add the minuend digit
        DAA                     / adjust and set the borrow
        WRM                     / result replaces the minuend, register 0
        INC 5
        INC 7
        ISZ 8 SD1
    DN, BBL 0
"""

def digits(number, base, count=16):
    """A number as a list of digits, least significant first, padded with zeros."""
    return [(number // base ** i) % base for i in range(count)]

def fill(io, register, number, base):
    for i, d in enumerate(digits(number, base)):
        io.ram[(0, (register << 4) | i)] = d

def read_register(io, register):
    return [io.ram.get((0, (register << 4) | i), 0) for i in range(16)]

@cocotb.test()
async def test_manual_4_5_hex_addition(dut):
    # The manual's example: 381C + 69F2 = A20E. Second case: a carry that runs through four digits.
    rom = assemble(ADD_ROUTINE.replace("DAA_LINE", ""))
    first = True
    for a, b in [(0x381C, 0x69F2), (0xFFFF, 0x0001)]:
        io = RamIo()
        fill(io, 0, a, 16)
        fill(io, 1, b, 16)
        await run(dut, rom, steps=400, clock=first, io=io)
        first = False
        assert read_register(io, 1) == digits(a + b, 16), f"{a:X} + {b:X}"

@cocotb.test()
async def test_manual_4_6_hex_subtraction(dut):
    # The manual's example: 54BA - 14F6 = 3FC4. Second case: a borrow that runs through three digits.
    rom = assemble(SUB_ROUTINE)
    first = True
    for a, b in [(0x54BA, 0x14F6), (0x1000, 0x0001)]:
        io = RamIo()
        fill(io, 0, a, 16)
        fill(io, 1, b, 16)
        await run(dut, rom, steps=400, clock=first, io=io)
        first = False
        assert read_register(io, 1) == digits(a - b, 16), f"{a:X} - {b:X}"

@cocotb.test()
async def test_manual_4_7_decimal_addition(dut):
    # The manual's example: 469 + 329 = 798 (inserting DAA after ADM). Second case: 99 + 1 = 100.
    rom = assemble(ADD_ROUTINE.replace("DAA_LINE", "        DAA"))
    first = True
    for a, b in [(469, 329), (99, 1)]:
        io = RamIo()
        fill(io, 0, a, 10)
        fill(io, 1, b, 10)
        await run(dut, rom, steps=400, clock=first, io=io)
        first = False
        assert read_register(io, 1) == digits(a + b, 10), f"{a} + {b}"

@cocotb.test()
async def test_manual_4_8_decimal_subtraction(dut):
    # The manual's example: 51 - 38 = 13. Second case: 100 - 1 = 99 (a borrow through two digits).
    rom = assemble(DECIMAL_SUB_ROUTINE)
    first = True
    for a, b in [(51, 38), (100, 1)]:
        io = RamIo()
        fill(io, 0, a, 10)
        fill(io, 1, b, 10)
        await run(dut, rom, steps=400, clock=first, io=io)
        first = False
        assert read_register(io, 0) == digits(a - b, 10), f"{a} - {b}"



# ---------------------------------------------------------------------------
# Register file, register pairs, and the call stack
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_all_sixteen_registers(dut):
    # Give every register its own value (LDM + XCH), then read each one back (LD)
    setup = []
    for r in range(16):
        setup += [0xD0 | ((r + 1) & 0xF), 0xB0 | r]     # LDM r+1, XCH Rr
    first = True
    for r in range(16):
        acc, cy = await run(dut, load(setup + [0xA0 | r]), steps=100, clock=first)   # then LD Rr
        first = False
        assert acc == (r + 1) & 0xF, f"R{r}"


@cocotb.test()
async def test_inc_every_register(dut):
    # INC register r exactly r+1 times, for every register, then read each back (R15 wraps to 0)
    setup = []
    for r in range(16):
        setup += [0x60 | r] * (r + 1)                   # INC Rr, r+1 times
    first = True
    for r in range(16):
        acc, cy = await run(dut, load(setup + [0xA0 | r]), steps=300, clock=first)
        first = False
        assert acc == (r + 1) & 0xF, f"R{r}"


@cocotb.test()
async def test_fim_every_pair(dut):
    # FIM into all 8 register pairs: pair p gets high nibble p and low nibble 15-p
    setup = []
    for p in range(8):
        setup += [0x20 | (p << 1), (p << 4) | (15 - p)]  # FIM pP, p<<4 | 15-p
    first = True
    for r in range(16):
        expected = r // 2 if r % 2 == 0 else 15 - r // 2  # even register = high nibble
        acc, cy = await run(dut, load(setup + [0xA0 | r]), steps=60, clock=first)
        first = False
        assert acc == expected, f"R{r}"


@cocotb.test()
async def test_src_every_pair(dut):
    # SRC through each of the 8 register pairs, then write a different value to each address
    io = RamIo()
    program, expected = [], {}
    for p in range(8):
        address = (p * 0x21) & 0xFF
        program += [0x20 | (p << 1), address,            # FIM pP, address
                    0x21 | (p << 1),                     # SRC pP
                    0xD0 | (p + 1),                      # LDM p+1
                    0xE0]                                # WRM
        expected[(0, address)] = p + 1
    await run(dut, load(program), steps=150, io=io)
    assert io.ram == expected


@cocotb.test()
async def test_fin_every_destination_pair(dut):
    # FIN into each pair 1 to 7: loads the ROM byte at 0x40, and leaves R0 R1 (the address) alone
    first = True
    for p in range(1, 8):
        for register, expected in [(2 * p, 0xA), (2 * p + 1, 0x5), (0, 0x4), (1, 0x0)]:
            rom = load([0x20, 0x40,                       # FIM 0P 0x40
                        0x30 | (p << 1),                  # FIN pP
                        0xA0 | register])                 # LD register
            rom[0x40] = 0xA5
            acc, cy = await run(dut, rom, steps=60, clock=first)
            first = False
            assert acc == expected, f"FIN {p}P, R{register}"


@cocotb.test()
async def test_four_nested_calls(dut):
    # Four JMS in a row. The stack holds only 3 addresses, so the outermost one is lost, but the
    # three innermost returns must work. The outermost routine therefore never executes BBL.
    rom = assemble("""
        ORG 0
        JMS A
    S0, JUN S0
        ORG 0x100
    A,  JMS B
        INC 1                   / A: runs after B returns (the 3rd return)
        LD 1                    / acc = how many routines ran their INC
    S1, JUN S1                  / A never returns
        ORG 0x200
    B,  JMS C
        INC 1
        BBL 0
        ORG 0x300
    C,  JMS D
        INC 1
        BBL 0
        ORG 0x400
    D,  INC 1
        BBL 0
    """)
    acc, cy = await run(dut, rom, steps=100)
    assert acc == 4                                       # D, C, B and A each ran INC once
