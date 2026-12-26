`timescale 1ns/1ps
// Drive only the host interface. Every observed result comes from a RAM read.
module tb_pe_replay;
    bit clk, rst_n, load_valid, start, read_en;
    bit [31:0] load_data;
    bit [7:0] read_addr;
    wire load_ready, start_ready, busy, done, read_valid;
    wire [8:0] loaded, cycles, result_count;
    wire [71:0] read_data;

    pe_replay board (.*);

    task automatic tick;
        #5 clk = 1;
        #5 clk = 0;
    endtask

    task automatic reset;
        rst_n = 0;
        tick();
        if (busy || done || loaded != 0 || result_count != 0 || read_valid)
            $fatal(1, "Reset did not clear host state");
        rst_n = 1;
        tick();
    endtask

    task automatic push(input logic [31:0] data);
        if (!load_ready) $fatal(1, "Unexpected load backpressure");
        load_valid = 1;
        load_data = data;
        tick();
        load_valid = 0;
    endtask

    task automatic run_batch(input integer n);
        if (!start_ready || int'(loaded) != n) $fatal(1, "Bad batch size %0d", n);
        start = 1;
        tick();
        if (!busy || done || cycles != 0) $fatal(1, "Failed to launch");
        // Commands on the first busy edge must not disturb the active job.
        load_valid = 1;
        read_en = 1;
        for (int i = 0; i < n + 5; i++) begin
            if (!busy || load_ready || start_ready || read_valid)
                $fatal(1, "Host access during replay at %0d", i);
            tick();
            start = 0;
            load_valid = 0;
            read_en = 0;
        end
        if (busy || !done || loaded != 0 || int'(cycles) != n + 4 ||
            int'(result_count) > n)
            $fatal(1, "Bad completion, length=%0d cycles=%0d count=%0d", n, cycles, result_count);
    endtask

    task automatic read_slot(input int addr);
        read_addr = addr[7:0];
        read_en = 1;
        tick();
        read_en = 0;
        if (read_valid !== (addr < int'(result_count)))
            $fatal(1, "Bad read response for slot %0d", addr);
    endtask

    task automatic check_interface;
        reset();
        start = 1;
        tick();
        if (busy || done) $fatal(1, "Accepted empty batch");
        start = 0;
        tick();
        push(32'h07020101);
        start = 1;
        tick();
        start = 0;
        tick();
        reset(); // External reset discards the pending pair.

        // Four one-beat dots provide the first four results of the next
        // batch. Then 256 consecutive writes must fill every output slot.
        repeat (4) push(32'h07020101);
        run_batch(4);
        if (result_count != 0) $fatal(1, "Result escaped early");
        read_slot(0);
        repeat (256) push(32'h07020101);
        if (load_ready) $fatal(1, "Input RAM overrun");
        load_data = 32'h08000000;
        load_valid = 1;
        tick();
        load_valid = 0;
        run_batch(256);
        if (result_count != 256) $fatal(1, "Output RAM did not fill");
        for (int i = 255; i >= 0; i--) begin
            read_slot(i);
            if (read_data !== {i[7:0], 32'd2, 32'd1}) $fatal(1, "Bad RAM slot %0d", i);
        end
        // A vector reset on the second tick must cancel the other three
        // pending results, even across a one-word batch boundary.
        push(0);
        run_batch(1);
        read_slot(0);
        if (result_count != 1 || read_data !== {8'd0, 32'd2, 32'd1})
            $fatal(1, "Missing carried pair");
        read_slot(1);
        push(32'h08000000);
        run_batch(1);
        repeat (4) push(0);
        run_batch(4);
        if (result_count != 0) $fatal(1, "Reset leaked an old result");
    endtask

    initial begin
        string vectors, trace_path;
        integer src, dst, status, n, base, batch, batches;
        logic [31:0] data;
        check_interface();
        reset();
        if (!$value$plusargs("vectors=%s", vectors) ||
            !$value$plusargs("trace=%s", trace_path))
            $fatal(1, "Expected +vectors=PATH +trace=PATH");
        if (!$value$plusargs("batch=%d", batch)) batch = 256;
        if (batch < 1 || batch > 256) $fatal(1, "Batch size must be 1..256");
        src = $fopen(vectors, "r");
        dst = $fopen(trace_path, "w");
        if (src == 0 || dst == 0) $fatal(1, "Cannot open stimulus or trace file");
        base = 0;
        batches = 0;
        status = $fscanf(src, "%h", data);
        while (status == 1) begin
            n = 0;
            while (n < batch && status == 1) begin
                push(data);
                n++;
                status = $fscanf(src, "%h", data);
            end
            run_batch(n);
            for (int i = 0; i < int'(result_count); i++) begin
                read_slot(i);
                $fdisplay(dst, "%0d %0d %0d", base + int'(read_data[71:64]),
                          $signed(read_data[31:0]), $signed(read_data[63:32]));
            end
            base += n;
            batches++;
        end
        if (!$feof(src) || base == 0) $fatal(1, "Bad stimulus at cycle %0d", base);
        $fdisplay(dst, "END %0d", base);
        $fclose(src);
        $fclose(dst);
        $display("Replay: %0d batches, up to %0d words each", batches, batch);
        $finish;
    end
endmodule
