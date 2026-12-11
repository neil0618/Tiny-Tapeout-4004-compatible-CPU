/*
 * Copyright (c) 2026 Neil
 * SPDX-License-Identifier: Apache-2.0
 *
 * 4004-compatible CPU core.
 * Commit 1: state, reset and instruction fetch only.
 * Commit 2: jump, call and register instructions.
 * Commit 3: accumulator, RAM and I/O instructions
 *
 * All 46 instructions implemented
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
  localparam S_EX = 2'd2; // Execute instruction

  reg [1:0] stage; // Current stage
  reg [11:0] pc; // Program Counter: ROM address of the next byte to fetch
  reg [7:0] ir1; // Instruction Register 1: holds the first byte of the current instruction
  reg [7:0] ir2; // Instruction Register 2: holds the second byte of the current instruction

  reg [3:0] r [0:15]; // 16 4-bit index registers (R0 to R15)
  reg [3:0] acc; // Accumulator: The main working register
  reg cy; // Carry Flag: set on arithmetic overflow, or by the bit shifted out of a rotate. After SUB or SBM, 1 means "no borrow"
  reg [11:0] stk0, stk1, stk2; // 3 level return stack
  reg [2:0] bank; // RAM bank selected by DCL (the host uses it to pick a RAM chip)
  reg [7:0] src; // Address sent by the last SRC instruction

  integer i; // Loop counter for clearing registers

  wire [3:0] op = ir1[7:4]; // Opcode Family (top 4 bits)
  wire [3:0] lo = ir1[3:0]; // Register Number or Immediate Value (bottom 4 bits)
  wire [3:0] rv = r[lo]; // Value at register that lo names
  wire [2:0] pr = lo[3:1]; // Register Pair Number: pair n is R2n and R2n+1
  wire [3:0] rv_inc = rv + 4'd1; // Register lo plus 1 (wraps from 15 to 0)
  wire jcn_taken = lo[3] ^ ((lo[2] & (acc == 4'd0)) | (lo[1] & cy) | (lo[0] & ~test_n));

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

  // Core: Fetches instructions from ROM, and executes them
  always @(posedge clk) begin
    if (!rst_n) begin
      stage <= S_F1;
      pc <= 12'd0;
      acc  <= 4'd0;
      cy   <= 1'b0;
      stk0 <= 12'd0;
      stk1 <= 12'd0;
      stk2 <= 12'd0;
      bank <= 3'd0;
      src <= 8'd0;
      for (i = 0; i < 16; i = i + 1) r[i] <= 4'd0;
    end else if (en) begin
      case (stage)
        S_F1: begin // Fetch the first byte of the instruction
          ir1 <= rom_data;
          pc <= pc + 12'd1;
          stage <= is_two_byte({rom_data[7:4], rom_data[0]}) ? S_F2 : S_EX;
        end
        S_F2: begin // Fetch the second byte of the instruction (only for 2-byte instructions)
          ir2 <= rom_data;
          pc <= pc + 12'd1;
          stage <= S_EX;
        end
        S_EX: begin
          stage <= S_F1; // Every instruction goes back to fetch after executing
          case (op)
            4'h0: ; // NOP: Nothing to do
            4'h1: if (jcn_taken) pc[7:0] <= ir2; // JCN: if the condition holds, jump within the current page to ir2
            4'h2: begin
              if (!lo[0]) begin // FIM: Load register pair pr with the byte in ir2
                r[{pr, 1'b0}] <= ir2[7:4];
                r[{pr, 1'b1}] <= ir2[3:0];
              end else begin // SRC: Save the register pair as the address for later RAM and I/O instructions
                src <= {r[{pr, 1'b0}], r[{pr, 1'b1}]};
              end
            end
            4'h3: begin
              if (!lo[0]) begin // FIN: Load register pair pr with the ROM byte at {page, R0, R1}
                r[{pr, 1'b0}] <= rom_data[7:4];
                r[{pr, 1'b1}] <= rom_data[3:0];
              end else begin    // JIN: Jump within the page to the address held in register pair pr
                pc[7:0] <= {r[{pr, 1'b0}], r[{pr, 1'b1}]};
              end
            end
            4'h4: pc <= {lo, ir2}; // JUN: Jump to the address formed by the 4-bit register number and the second byte of the instruction
            4'h5: begin // JMS: Push return address (pc) onto the stack, then jump to {lo, ir2}
              stk2 <= stk1;
              stk1 <= stk0;
              stk0 <= pc;
              pc <= {lo, ir2};
            end
            4'h6: r[lo] <= rv_inc; // INC: Add 1 to register lo, no carry change
            4'h7: begin // ISZ: Add 1 to register lo, and jump within the page to ir2 if the result is not 0
              r[lo] <= rv_inc;
              if (rv_inc != 4'd0) pc[7:0] <= ir2;
            end
            4'h8: {cy, acc} <= {1'b0, acc} + {1'b0, rv} + {4'b0, cy}; // ADD: Add value at register lo to acc with carry
            4'h9: {cy, acc} <= {1'b0, acc} + {1'b0, ~rv} + {4'b0, ~cy}; // SUB: Subtract value at register lo and carry from acc, carry out 1 means no borrow
            4'hA: acc <= rv; // LD: Copy register lo into acc
            4'hB: begin // XCH: Swap acc and register lo
              acc   <= rv;
              r[lo] <= acc;
            end
            4'hC: begin // BBL: Pop return address from stack into pc, and load lo into acc
              pc <= stk0;
              stk0 <= stk1;
              stk1 <= stk2;
              acc <= lo;
            end
            4'hD: acc <= lo; // LDM: Load the 4-bit number in the instruction into acc
            4'hE: begin // RAM and I/O instructions
              case (lo)
                4'h8: {cy, acc} <= {1'b0, acc} + {1'b0, ~io_rdata} + {4'b0, ~cy}; // SBM: subtract RAM value from acc
                4'hB: {cy, acc} <= {1'b0, acc} + {1'b0, io_rdata} + {4'b0, cy}; // ADM: add RAM value to acc
                4'h9, 4'hA, 4'hC, 4'hD, 4'hE, 4'hF: acc <= io_rdata; // RDM, RDR, RD0 to RD3: load acc from the host
                default: ; // For the write instructions (WRM, WMP, WRR, WPM, WR0 to WR3) the host handles them, the core changes nothing
              endcase
            end
            4'hF: begin // Accumulator and carry instructions
              case (lo)
                4'h0: begin // CLB: Clears acc and carry
                  acc <= 4'd0;
                  cy <= 1'b0;
                end
                4'h1: cy <= 1'b0; // CLC: Clears carry
                4'h2: {cy, acc} <= {1'b0, acc} + 5'd1; // IAC: Increments acc by one, and carry is set when acc wraps
                4'h3: cy <= ~cy; // CMC: Flips carry
                4'h4: acc <= ~acc; // CMA: Flips every bit of acc
                4'h5: {cy, acc} <= {acc, cy}; // RAL: Rotate left through carry
                4'h6: {acc, cy} <= {cy, acc}; // RAR: Rotate right through carry
                4'h7: begin // TCC: acc takes the value of carry, and carry is cleared
                  acc <= {3'b000, cy};
                  cy <= 1'b0;
                end
                4'h8: {cy, acc} <= {1'b0, acc} + 5'd15; // DAC: Decrement acc by 1 (adding 15 is the same as subtracting 1), carry is 1 unless acc was 0 (no borrow)
                4'h9: begin // TCS: acc becomes 9 if carry is 0, or 10 if carry is 1, then clear carry
                  acc <= cy ? 4'd10 : 4'd9;
                  cy  <= 1'b0;
                end
                4'hA: cy <= 1'b1; // STC: Set carry
                4'hB: begin // DAA: Decimal adjust, add 6 to skip the unused codes 10 to 15
                  if (cy || (acc > 4'd9)) begin
                    acc <= acc + 4'd6;
                    cy <= cy | (acc > 4'd9);
                  end
                end
                4'hC: begin // KBP: Convert a one-hot value in acc to its bit number (1 to 4), 15 means error
                  case (acc)
                    4'b0000: acc <= 4'd0;
                    4'b0001: acc <= 4'd1;
                    4'b0010: acc <= 4'd2;
                    4'b0100: acc <= 4'd3;
                    4'b1000: acc <= 4'd4;
                    default: acc <= 4'd15;
                  endcase
                end
                4'hD: bank <= acc[2:0]; // DCL: Select the RAM bank for later I/O instructions, from the low 3 bits of acc
                default: ; // Unused opcodes FE and FF do nothing
              endcase
            end
            default: ; // Not reachable, all opcodes are handled, left for safety
          endcase
        end
        default: stage <= S_F1; // Stage 3 is never used, so recover to fetch
      endcase
    end
  end

  // Address sent to ROM is pc, except during execute, when it is FIN's data address {page, R0, R1}
  assign rom_addr = (stage == S_EX) ? {pc[11:8], r[0], r[1]} : pc;

  // Debug outputs
  assign dbg_acc = acc;
  assign dbg_cy = cy;

  // I/O pins to the host
  assign io_addr = {bank, src};
  assign io_en = (stage == S_EX) && (op == 4'hE);
  assign io_wr = ~lo[3];
  assign io_sel = lo;
  assign io_wdata = acc;

endmodule
