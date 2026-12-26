`timescale 1ns/1ps
// Single-clock 8N1 transceiver. Use at least 8 clocks per bit.
module uart_8n1 #(
    parameter integer CLKS_PER_BIT = 434
) (
    input wire clk, rst_n, rx,
    output wire tx,
    output reg rx_valid, rx_error,
    output reg [7:0] rx_data,
    input wire tx_valid,
    input wire [7:0] tx_data,
    output wire tx_ready
);
    localparam integer CW = $clog2(CLKS_PER_BIT);
    localparam [CW-1:0] PERIOD = CW'(CLKS_PER_BIT - 1);
    localparam [CW-1:0] HALF = CW'(CLKS_PER_BIT / 2 - 1);
    (* ASYNC_REG = "TRUE" *) reg [1:0] sync_rx;
    reg [CW-1:0] rx_timer, tx_timer;
    reg [3:0] rx_bit, tx_left;
    reg [7:0] rx_shift;
    reg [9:0] tx_shift;

    always @(posedge clk) begin
        rx_valid <= 0;
        rx_error <= 0;
        sync_rx <= {sync_rx[0], rx};
        if (!rst_n) begin
            sync_rx <= 2'b11;
            rx_bit <= 0;
            rx_timer <= 0;
        end else if (rx_bit == 0) begin
            if (!sync_rx[1]) begin
                rx_bit <= 1;
                rx_timer <= HALF;
            end
        end else if (rx_timer != 0) begin
            rx_timer <= rx_timer - 1'b1;
        end else begin
            rx_timer <= PERIOD;
            rx_bit <= rx_bit + 1'b1;
            if (rx_bit == 1) begin
                if (sync_rx[1]) rx_bit <= 0; // False start.
            end else if (rx_bit == 10) begin
                rx_bit <= 0;
                rx_valid <= sync_rx[1];
                rx_error <= !sync_rx[1];
                rx_data <= rx_shift;
            end else begin
                rx_shift <= {sync_rx[1], rx_shift[7:1]};
            end
        end
    end

    assign tx_ready = tx_left == 0;
    assign tx = tx_shift[0];
    always @(posedge clk) begin
        if (!rst_n) begin
            tx_shift <= '1;
            tx_timer <= 0;
            tx_left <= 0;
        end else if (tx_ready) begin
            if (tx_valid) begin
                tx_shift <= {1'b1, tx_data, 1'b0};
                tx_timer <= PERIOD;
                tx_left <= 10;
            end
        end else if (tx_timer == 0) begin
            tx_shift <= {1'b1, tx_shift[9:1]};
            tx_left <= tx_left - 1'b1;
            tx_timer <= PERIOD;
        end else begin
            tx_timer <= tx_timer - 1'b1;
        end
    end
endmodule
