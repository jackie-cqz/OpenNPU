`timescale 1ns/1ps
// Replay one 32-bit stimulus word per clock. The DUT never sees expected data.
module tb_pe_int8;
    bit clk;
    logic [31:0] stimulus;
    wire valid;
    wire signed [31:0] acc0, acc1;

    opennpu_pe_dsp_slice #(.FOLD_ROLE(0), .ENABLE_M1_FOLD(0)) dut (
        .clk(clk), .rst_n(!stimulus[27]), .is_int8(1'b1),
        .k_valid(stimulus[24]), .k_first(stimulus[25]), .k_last(stimulus[26]),
        .a_s16({{8{stimulus[7]}}, stimulus[7:0]}),
        .b0_s16({{8{stimulus[15]}}, stimulus[15:8]}),
        .b1_s8(stimulus[23:16]),
        .fold_en(1'b0), .fold_mul_v(1'b0), .fold_raw1_s23('0), .fold_even_s34('0),
`ifdef OPENNPU_160M
        .bfp_hold_valid_d(),
`endif
        .bfp_hold_valid(), .bfp_hold_sum(), .bfp_hold_hi3(), .fold_out_valid(),
        .int8_out_valid(valid), .int8_acc0(acc0), .int8_acc1(acc1)
    );

    task automatic tick(input logic [31:0] word_in);
        stimulus = word_in;
        #5 clk = 1;
        // Read stable outputs at the falling edge.
        #5 clk = 0;
    endtask

    // Stream all single-product triples without writing millions of trace lines.
    // This oracle uses two simple signed products, independent of DUT packing.
    task automatic exhaustive;
        localparam int COUNT = 1 << 24;
        localparam int LATENCY = 4;
        int index, x, y;
        tick(32'h08000000);
        for (int t = 0; t <= COUNT + LATENCY; t++) begin
            tick(t < COUNT ? {8'h07, t[23:0]} : 32'd0);
            index = t - LATENCY;
            if (valid !== (index >= 0 && index < COUNT))
                $fatal(1, "Wrong valid at cycle %0d", t);
            if (valid) begin
                x = $signed(index[7:0]) * $signed(index[15:8]);
                y = $signed(index[7:0]) * $signed(index[23:16]);
                if (acc0 !== x || acc1 !== y)
                    $fatal(1, "Input %06x: expected (%0d,%0d), got (%0d,%0d)",
                           index, x, y, acc0, acc1);
            end
        end
        $display("PASS exhaustive: %0d INT8 triples, both outputs and valid", COUNT);
    endtask

    task automatic replay;
        string vectors, trace_path;
        logic [31:0] word_in;
        integer src, dst, cycle, status;
        if (!$value$plusargs("vectors=%s", vectors) ||
            !$value$plusargs("trace=%s", trace_path))
            $fatal(1, "Expected +vectors=PATH +trace=PATH");
        src = $fopen(vectors, "r");
        dst = $fopen(trace_path, "w");
        if (src == 0 || dst == 0) $fatal(1, "Cannot open stimulus or trace file");
        cycle = 0;
        status = $fscanf(src, "%h", word_in);
        while (status == 1) begin
            tick(word_in);
            if (valid)
                $fdisplay(dst, "%0d %0d %0d", cycle, acc0, acc1);
            cycle++;
            status = $fscanf(src, "%h", word_in);
        end
        if (!$feof(src) || cycle == 0) $fatal(1, "Bad stimulus at cycle %0d", cycle);
        $fdisplay(dst, "END %0d", cycle);
        $fclose(src);
        $fclose(dst);
    endtask

    initial begin
        if ($test$plusargs("exhaustive")) exhaustive();
        else replay();
        $finish;
    end
endmodule
