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