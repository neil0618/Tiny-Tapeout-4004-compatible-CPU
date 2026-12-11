# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

async def reset(dut):
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0x80      # bit 7 is the TEST pin; 1 = not asserted
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1          # released right after a rising edge, so we are in phase 0

async def step(dut, rom, io_in=0):
    """One CPU step = 4 clocks. Returns (rom_addr, io_en, acc, cy)."""
    await FallingEdge(dut.clk)   # phase 0: ROM address
    rom_addr = ((int(dut.uio_out.value) & 0x0F) << 8) | int(dut.uo_out.value)

    await FallingEdge(dut.clk)   # phase 1: io flags, now we answer
    io_en = int(dut.uio_out.value[3])    # read bit 3 only: other bits can be X after reset
    dut.ui_in.value = (io_in & 0x0F) if io_en else rom[rom_addr]

    await FallingEdge(dut.clk)   # phase 2: io_sel and io_wdata, unused for now

    await FallingEdge(dut.clk)   # phase 3: acc and carry
    uo = int(dut.uo_out.value)
    return rom_addr, io_en, uo & 0x0F, (uo >> 4) & 1

async def run(dut, rom, steps=40, io_in=0):
    """Reset the chip, run a fixed number of steps, return the final (acc, cy)."""
    cocotb.start_soon(Clock(dut.clk, 10, unit="us").start())
    await reset(dut)
    for _ in range(steps):
        _, _, acc, cy = await step(dut, rom, io_in)
    return acc, cy

def load(program):
    """Make a 4096-byte ROM that starts with the given list of bytes."""
    rom = bytearray(4096)
    rom[0:len(program)] = bytes(program)
    return rom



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
