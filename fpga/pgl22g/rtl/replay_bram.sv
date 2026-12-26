`timescale 1ns/1ps
// Single-port synchronous RAM. Ownership switches between host and replay.
// Reset the controller's counts, never the storage array or its output register.
module replay_bram #(
    parameter integer WIDTH = 32
) (
    input wire clk,
    input wire en,
    input wire we,
    input wire [7:0] addr,
    input wire [WIDTH-1:0] wdata,
    output reg [WIDTH-1:0] rdata
);
    reg [WIDTH-1:0] mem [0:255];

    always @(posedge clk) begin
        if (en) begin
            if (we) mem[addr] <= wdata;
            else    rdata <= mem[addr];
        end
    end
endmodule
