/*
 * Copyright (c) 2026 Neil
 * SPDX-License-Identifier: Apache-2.0
 *
 * Placeholder 4004 core: every output is tied to 0 so the wrapper builds.
 */
`default_nettype none

module i4004 (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        en,
    input  wire        test_n,
    // program ROM interface
    output wire [11:0] rom_addr,
    input  wire [7:0]  rom_data,
    // RAM / ROM-port / status-char interface
    output wire        io_en,
    output wire        io_wr,
    output wire [3:0]  io_sel,
    output wire [10:0] io_addr,
    output wire [3:0]  io_wdata,
    input  wire [3:0]  io_rdata,
    // debug
    output wire [3:0]  dbg_acc,
    output wire        dbg_cy
);

    assign rom_addr = 12'd0;
    assign io_en    = 1'b0;
    assign io_wr    = 1'b0;
    assign io_sel   = 4'd0;
    assign io_addr  = 11'd0;
    assign io_wdata = 4'd0;
    assign dbg_acc  = 4'd0;
    assign dbg_cy   = 1'b0;

    // Unused inputs
    wire _unused = &{clk, rst_n, en, test_n, rom_data, io_rdata, 1'b0};

endmodule