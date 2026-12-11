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
    await FallingEdge(dut.clk)   # phase 0: ROM address
    rom_addr = ((int(dut.uio_out.value) & 0x0F) << 8) | int(dut.uo_out.value)

    await FallingEdge(dut.clk)   # phase 1: io flags, now we answer
    io_en = int(dut.uio_out.value[3])    # read bit 3 only: other bits can be X after reset
    dut.ui_in.value = (io_in & 0x0F) if io_en else rom[rom_addr]

    await FallingEdge(dut.clk)   # phase 2: io_sel and io_wdata, unused for now

    await FallingEdge(dut.clk)   # phase 3: acc and carry
    uo = int(dut.uo_out.value)
    return rom_addr, io_en, uo & 0x0F, (uo >> 4) & 1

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