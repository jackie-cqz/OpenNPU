`timescale 1ns/1ps
// Host loads 1..256 logical cycles, launches, then reads timestamped results.
// All ports share clk. An external reset aborts the entire stream. A reset
// *word* affects only the PE and in-flight results, not the batch controller.
module pe_replay (
    input  wire clk, rst_n,
    input  wire load_valid,
    output wire load_ready,
    input  wire [31:0] load_data,
    output reg  [8:0] loaded,
    input  wire start,
    output wire start_ready,
    output reg  busy, done,
    output reg  [8:0] cycles, result_count,
    input  wire read_en,
    input  wire [7:0] read_addr,
    output reg  read_valid,
    output wire [71:0] read_data
);
    localparam [8:0] LATENCY = 9'd4;
    assign start_ready = rst_n && !busy && loaded != 0;
    assign load_ready = rst_n && !busy && !start && loaded < 9'd256;
    wire launch = start && start_ready;
    wire push = load_valid && load_ready;
    wire read_result = rst_n && done && !launch && read_en &&
                       {1'b0, read_addr} < result_count;

    // Prefetch word 0 on launch. Each feed edge also fetches the next word.
    wire feed = busy && cycles < loaded;
    wire prefetch = launch || (feed && cycles + 9'd1 < loaded);
    wire [7:0] fetch_addr = launch ? 8'd0 : cycles[7:0] + 8'd1;
    wire [31:0] word_in;
    replay_bram #(.WIDTH(32)) input_ram (
        .clk(clk), .en(push || prefetch), .we(push),
        .addr(push ? loaded[7:0] : fetch_addr), .wdata(load_data), .rdata(word_in)
    );

    wire vector_reset = feed && word_in[27];
    // This adapter uses only the INT8 outputs. Keep the unused interfaces
    // explicit for lint and for builds with the extra high-frequency port.
    wire [3:0] unused_reserved = word_in[31:28];
    wire unused_bfp_valid, unused_fold_valid;
    wire signed [37:0] unused_bfp_sum;
    wire [2:0] unused_bfp_hi;
`ifdef OPENNPU_160M
    wire unused_bfp_valid_d;
`endif
    wire pe_valid;
    wire [31:0] acc0, acc1;
    opennpu_pe_dsp_slice #(.FOLD_ROLE(0), .ENABLE_M1_FOLD(0)) dut (
        .clk(clk), .rst_n(rst_n && !vector_reset), .is_int8(1'b1),
        .k_valid(feed && word_in[24]), .k_first(word_in[25]), .k_last(word_in[26]),
        .a_s16({{8{word_in[7]}}, word_in[7:0]}),
        .b0_s16({{8{word_in[15]}}, word_in[15:8]}), .b1_s8(word_in[23:16]),
        .fold_en(1'b0), .fold_mul_v(1'b0), .fold_raw1_s23('0), .fold_even_s34('0),
`ifdef OPENNPU_160M
        .bfp_hold_valid_d(unused_bfp_valid_d),
`endif
        .bfp_hold_valid(unused_bfp_valid), .bfp_hold_sum(unused_bfp_sum),
        .bfp_hold_hi3(unused_bfp_hi), .fold_out_valid(unused_fold_valid),
        .int8_out_valid(pe_valid), .int8_acc0(acc0), .int8_acc1(acc1)
    );

    // A registered PE result is visible to this writer on the following edge.
    // Drain physical clocks between batches without advancing logical time:
    // the four results due beyond this batch belong to the next four ticks.
    // For short batches we consume each old slot before overwriting it.
    reg [3:0] tail_valid;
    reg [63:0] tail_data [0:3];
    wire capture = busy && cycles != 0;
    wire [8:0] tick = cycles - 9'd1;
    wire [1:0] slot = tick[1:0];
    wire [1:0] tail_slot = slot - loaded[1:0];
    wire valid = tick < LATENCY ? tail_valid[slot] : pe_valid;
    wire [63:0] pair = tick < LATENCY ? tail_data[slot] : {acc1, acc0};
    wire store = rst_n && capture && tick < loaded && valid;

    always @(posedge clk) begin
        if (!rst_n || vector_reset) begin
            tail_valid <= 0;
        end else if (capture && tick >= loaded) begin
            tail_valid[tail_slot] <= valid;
            tail_data[tail_slot] <= pair;
        end
    end

    replay_bram #(.WIDTH(72)) output_ram (
        .clk(clk), .en(store || read_result), .we(store),
        .addr(store ? result_count[7:0] : read_addr),
        .wdata({tick[7:0], pair}), .rdata(read_data)
    );

    always @(posedge clk) begin
        read_valid <= read_result;
        if (!rst_n) begin
            loaded <= 0;
            cycles <= 0;
            result_count <= 0;
            busy <= 0;
            done <= 0;
        end else if (launch) begin
            cycles <= 0;
            result_count <= 0;
            busy <= 1;
            done <= 0;
        end else if (busy) begin
            if (store) result_count <= result_count + 9'd1;
            if (cycles == loaded + LATENCY) begin
                loaded <= 0;
                busy <= 0;
                done <= 1;
            end else begin
                cycles <= cycles + 9'd1;
            end
        end else if (push) begin
            loaded <= loaded + 9'd1;
        end
    end
endmodule
