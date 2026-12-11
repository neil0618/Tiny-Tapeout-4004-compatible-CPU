/*
 * Copyright (c) 2026 Neil
 * SPDX-License-Identifier: Apache-2.0
 *
 * 4004-compatible CPU wrapper. The core takes one step per 4 clocks (phases 0-3).
 * The pins show the core's request one phase at a time:
 *
 *   phase (uio_out[6:5]) | uo_out[7:0]           | uio_out[4:0]
 *   ---------------------|-----------------------|------------------------------
 *   0                    | rom_addr[7:0]         | {0, rom_addr[11:8]}
 *   1                    | io_addr[7:0]          | {io_wr, io_en, io_addr[10:8]}
 *   2                    | {io_sel, io_wdata}    | 0
 *   3                    | {3'b0, carry, acc}    | 0
 *
 *   ui_in[7:0]  host data: the ROM byte for rom_addr, or a nibble for an I/O read
 *   uio_in[7]   TEST input (JCN jumps when it reads 0)
 */

`default_nettype none

module tt_um_neil0618_4004_cpu (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  // Phase Counter: Cycles from 0 to 3
  reg [1:0] sub;
  always @(posedge clk) begin
    if (!rst_n) sub <= 2'd0;
    else sub <= sub + 2'd1;
  end

  // Step Enable: Allows the CPU core to advance every 4 clock cycles
  wire en = (sub == 2'd3);

  // Wires between the top level module and the CPU core
  wire [11:0] rom_addr;
  wire [10:0] io_addr;
  wire [3:0]  io_sel, io_wdata, dbg_acc;
  wire io_en, io_wr, dbg_cy;

  // Instantiate the 4004 CPU core
  i4004 cpu (
    .clk(clk), .rst_n(rst_n), .en(en), .test_n(uio_in[7]),
    .rom_addr(rom_addr), .rom_data(ui_in),
    .io_en(io_en), .io_wr(io_wr), .io_sel(io_sel), .io_addr(io_addr),
    .io_wdata(io_wdata), .io_rdata(ui_in[3:0]),
    .dbg_acc(dbg_acc), .dbg_cy(dbg_cy)
  );

  // Output Mux: What the output pins will show in each of the 4 phases
  reg [7:0] bus;
  reg [4:0] ext;
  always @* begin
    case (sub)
      2'd0: begin
        bus = rom_addr[7:0];
        ext = {1'b0, rom_addr[11:8]};
      end
      2'd1: begin
        bus = io_addr[7:0];
        ext = {io_wr, io_en, io_addr[10:8]};
      end
      2'd2: begin
        bus = {io_sel, io_wdata};
        ext = 5'd0;
      end
      default: begin
        bus = {3'b000, dbg_cy, dbg_acc};
        ext = 5'd0;
      end
    endcase
  end

  // Driving the output pins

  // uo_out: the 8 dedicated output pins carry this phase's bus value
  assign uo_out = bus;
  // uio_out: values on the bidirectional pins: [7] unused (0), [6:5] phase number, [4:0] bus ext
  assign uio_out = {1'b0, sub, ext};
  // uio_oe: direction per pin (1 = chip drives it, 0 = input). uio[7] is the TEST input, the rest are outputs
  assign uio_oe = 8'b0111_1111;

  // Unused input pins
  wire _unused = &{ena, uio_in[6:0], 1'b0};

endmodule
