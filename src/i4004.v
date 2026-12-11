/*
 * Copyright (c) 2026 Neil
 * SPDX-License-Identifier: Apache-2.0
 *
 * 4004-compatible CPU core.
 * Commit 1: state, reset and instruction fetch only.
 * The execute step does nothing yet.
 */

`default_nettype none

module i4004 (
  input  wire        clk,
  input  wire        rst_n,
  input  wire        en,
  input  wire        test_n,
  output wire [11:0] rom_addr,
  input  wire [7:0]  rom_data,
  output wire        io_en,
  output wire        io_wr,
  output wire [3:0]  io_sel,
  output wire [10:0] io_addr,
  output wire [3:0]  io_wdata,
  input  wire [3:0]  io_rdata,
  output wire [3:0]  dbg_acc,
  output wire        dbg_cy
);

  // Stages of CPU operation
  localparam S_F1 = 2'd0; // Fetch first byte of instruction
  localparam S_F2 = 2'd1; // Fetch second byte of instruction (only for 2-byte instructions)
  localparam S_EX = 2'd2; // Execute instruction (not implemented yet)

  reg [1:0] stage; // Current stage
  reg [11:0] pc; // Program Counter: ROM address of the next byte to fetch
  reg [7:0] ir1; // Instruction Register 1: holds the first byte of the current instruction
  reg [7:0] ir2; // Instruction Register 2: holds the second byte of the current instruction

  // Checks if the current instruction is 2 bytes
  function is_two_byte;
    input [4:0] opcode_bits;
    begin
      case (opcode_bits[4:1])
        4'h1, 4'h4, 4'h5, 4'h7: is_two_byte = 1'b1; // JCN, JUN, JMS, ISZ
        4'h2: is_two_byte = ~opcode_bits[0]; // FIM is 2 bytes, SRC is 1 byte based on the LSB
        default: is_two_byte = 1'b0;
      endcase
    end
  endfunction

  // Fetch Engine: reads the next instruction from ROM, one byte at a time, and advances the program counter
  always @(posedge clk) begin
    if (!rst_n) begin
      stage <= S_F1;
      pc <= 12'd0;
    end else if (en) begin
      case (stage)
        S_F1: begin
          ir1 <= rom_data;
          pc <= pc + 12'd1;
          stage <= is_two_byte({rom_data[7:4], rom_data[0]}) ? S_F2 : S_EX;
        end
        S_F2: begin
          ir2 <= rom_data;
          pc <= pc + 12'd1;
          stage <= S_EX;
        end
        default: stage <= S_F1;   // S_EX: nothing to execute yet
      endcase
    end
  end

  assign rom_addr = pc;

  // Not built yet
  assign io_en    = 1'b0;
  assign io_wr    = 1'b0;
  assign io_sel   = 4'd0;
  assign io_addr  = 11'd0;
  assign io_wdata = 4'd0;
  assign dbg_acc  = 4'd0;
  assign dbg_cy   = 1'b0;

  // Unused inputs
  wire _unused = &{test_n, io_rdata, ir1, ir2, 1'b0};

endmodule