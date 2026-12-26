`timescale 1ns/1ps
// Stop-and-wait serial adapter for pe_replay. One outstanding request at a time.
module uart_replay #(
    parameter integer CLKS_PER_BIT = 434
) (
    input wire clk, rst_n, rx,
    output wire tx
);
    localparam [7:0] SOF = 8'h7e, EOF_BYTE = 8'h7f, ESC = 8'h7d;
    localparam [7:0] PING = 1, INFO = 2, RESET = 3, WRITE = 16, RUN = 17,
                     READ = 18, CYCLES = 19, STATUS = 20;
    localparam [7:0] OK = 0, BAD_CRC = 1, BAD_FRAME = 2, BAD_CMD = 3, BAD_SEQ = 4;
    localparam [7:0] EMPTY = 0, LOADED = 1, COMPLETE = 2;
    typedef enum logic [3:0] {
        RECEIVE, DISPATCH, CLEAR, FETCH, PUSH, LAUNCH, WAIT_DONE,
        REPLY, HEADER, GET_RECORD, WAIT_RECORD, RECORD, CRC_HI, CRC_LO, FINISH
    } state_t;
    state_t state;

    function automatic [15:0] crc_step(input [15:0] crc, input [7:0] data);
        reg [15:0] c;
        begin
            c = crc ^ {data, 8'd0};
            for (integer i = 0; i < 8; i = i+1)
                c = (c << 1) ^ (c[15] ? 16'h1021 : 16'h0000);
            crc_step = c;
        end
    endfunction

    wire rx_valid, rx_error, tx_ready;
    wire [7:0] rx_data;
    reg [7:0] tx_raw;
    reg tx_valid, quote_tx;
    wire quote_needed = state != REPLY && state != FINISH &&
                        (tx_raw == SOF || tx_raw == EOF_BYTE || tx_raw == ESC);
    wire [7:0] tx_data = quote_tx ? tx_raw ^ 8'h20 : quote_needed ? ESC : tx_raw;
    wire accepted = tx_ready && tx_valid && (!quote_needed || quote_tx);
    uart_8n1 #(.CLKS_PER_BIT(CLKS_PER_BIT)) serial (
        .clk, .rst_n, .rx, .tx, .rx_valid, .rx_error, .rx_data,
        .tx_valid, .tx_data, .tx_ready
    );

    reg in_frame, quote_rx, malformed;
    reg [10:0] pos;
    reg [15:0] crc, batch, length, active_batch;
    reg [7:0] version, cmd, status, phase;
    wire [7:0] byte_in = quote_rx ? rx_data ^ 8'h20 : rx_data;
    wire data_byte = state == RECEIVE && in_frame && rx_valid &&
                     rx_data != SOF && rx_data != EOF_BYTE && rx_data != ESC;
    // Stage the entire WRITE before touching the PE. A CRC or length error
    // must leave even a partially accumulated dot product intact.
    reg [23:0] partial;
    reg [7:0] word_addr;
    wire stage_write = data_byte && pos >= 6 && pos < 1030 && pos[1:0] == 1;
    wire [31:0] staged_word;
    replay_bram #(.WIDTH(32)) staging (
        .clk, .en(stage_write || state == FETCH), .we(stage_write),
        .addr(word_addr), .wdata({byte_in, partial}), .rdata(staged_word)
    );

    wire load_ready, start_ready, busy, done, read_valid;
    wire [8:0] loaded, cycles, result_count;
    wire [71:0] read_data;
    reg [7:0] record_addr;
    pe_replay controller (
        .clk, .rst_n(rst_n && state != CLEAR),
        .load_valid(state == PUSH), .load_ready, .load_data(staged_word), .loaded,
        .start(state == LAUNCH), .start_ready, .busy, .done, .cycles, .result_count,
        .read_en(state == GET_RECORD), .read_addr(record_addr), .read_valid, .read_data
    );

    // Response prefix is six header bytes plus eight status bytes, LSB first.
    reg [111:0] shift;
    reg [3:0] left;
    // A new WRITE can coexist with the last batch's RAM contents. Never
    // report the previous cycle and result counts for the new batch.
    wire [15:0] reported_cycles = phase == COMPLETE ? {7'd0, cycles} : 16'd0;
    wire [15:0] reported_count = phase == COMPLETE ? {7'd0, result_count} : 16'd0;
    wire send_records = cmd == READ && status == OK && result_count != 0;
    wire send_info = cmd == INFO && status == OK;
    wire [15:0] reply_len = send_records ? 16'd8 + 16'd9 * {7'd0, result_count} :
                            send_info ? 16'd12 : 16'd8;
    always @* begin
        tx_valid = 1;
        case (state)
            REPLY: tx_raw = SOF;
            HEADER, RECORD: tx_raw = shift[7:0];
            CRC_HI: tx_raw = crc[15:8];
            CRC_LO: tx_raw = crc[7:0];
            FINISH: tx_raw = EOF_BYTE;
            default: begin tx_raw = 0; tx_valid = 0; end
        endcase
    end

    always @(posedge clk) begin
        if (!rst_n) begin
            state <= RECEIVE;
            phase <= EMPTY;
            active_batch <= 0;
            in_frame <= 0;
            quote_tx <= 0;
            quote_rx <= 0;
            word_addr <= 0;
            pos <= 0;
        end else begin
            if (tx_valid && tx_ready) quote_tx <= quote_needed && !quote_tx;
            case (state)
                RECEIVE: begin
                    if (rx_error) in_frame <= 0;
                    else if (rx_valid && rx_data == SOF) begin
                        in_frame <= 1;
                        malformed <= 0;
                        quote_rx <= 0;
                        pos <= 0;
                        word_addr <= 0;
                        crc <= 16'hffff;
                    end else if (in_frame && rx_valid && rx_data == EOF_BYTE) begin
                        in_frame <= 0;
                        if (pos >= 8) state <= DISPATCH;
                    end else if (in_frame && rx_valid && rx_data == ESC) begin
                        quote_rx <= 1;
                        if (quote_rx) malformed <= 1;
                    end else if (data_byte) begin
                        quote_rx <= 0;
                        if (quote_rx && byte_in != SOF && byte_in != EOF_BYTE && byte_in != ESC)
                            malformed <= 1;
                        if (pos == 1032) malformed <= 1;
                        else pos <= pos + 1'b1;
                        crc <= crc_step(crc, byte_in);
                        case (pos)
                            0: version <= byte_in;
                            1: cmd <= byte_in;
                            2: batch[7:0] <= byte_in;
                            3: batch[15:8] <= byte_in;
                            4: length[7:0] <= byte_in;
                            5: length[15:8] <= byte_in;
                            default: partial <= {byte_in, partial[23:8]};
                        endcase
                        if (stage_write) word_addr <= word_addr + 1'b1;
                    end
                end
                DISPATCH: begin
                    status <= OK;
                    state <= REPLY;
                    word_addr <= 0;
                    if (malformed || quote_rx || version != 1 ||
                        length != {5'd0, pos} - 16'd8 ||
                        (cmd == WRITE ? (length == 0 || length[1:0] != 0) : length != 0))
                        status <= BAD_FRAME;
                    else if (crc != 0) status <= BAD_CRC;
                    else case (cmd)
                        PING, INFO: status <= OK;
                        RESET: state <= CLEAR;
                        WRITE: begin
                            if (phase == LOADED ||
                                batch != (phase == EMPTY ? 16'd0 : active_batch + 16'd1))
                                status <= BAD_SEQ;
                            else state <= FETCH;
                        end
                        RUN: begin
                            if (phase == LOADED && batch == active_batch) state <= LAUNCH;
                            else status <= BAD_SEQ;
                        end
                        READ, CYCLES: begin
                            if (phase != COMPLETE || batch != active_batch) status <= BAD_SEQ;
                        end
                        STATUS: if (batch != active_batch) status <= BAD_SEQ;
                        default: status <= BAD_CMD;
                    endcase
                end
                CLEAR: begin
                    active_batch <= 0;
                    phase <= EMPTY;
                    state <= REPLY;
                end
                FETCH: state <= PUSH;
                PUSH: if (load_ready) begin
                    if ({1'b0, word_addr} + 9'd1 == length[10:2]) begin
                        active_batch <= batch;
                        phase <= LOADED;
                        state <= REPLY;
                    end else begin
                        word_addr <= word_addr + 1'b1;
                        state <= FETCH;
                    end
                end
                LAUNCH: if (start_ready) state <= WAIT_DONE;
                WAIT_DONE: if (!busy && done) begin
                    phase <= COMPLETE;
                    state <= REPLY;
                end
                REPLY: if (accepted) begin
                    shift <= {reported_count, reported_cycles, {7'd0, loaded},
                              phase, status, reply_len, batch, cmd | 8'h80, 8'd1};
                    left <= 14;
                    record_addr <= 0;
                    crc <= 16'hffff;
                    state <= HEADER;
                end
                HEADER, RECORD: if (accepted) begin
                    crc <= crc_step(crc, tx_raw);
                    shift <= shift >> 8;
                    left <= left - 1'b1;
                    if (left == 1) begin
                        if (state == HEADER && send_info) begin
                            shift <= {80'd0, "8IEP"}; // PEI8 in wire order
                            left <= 4;
                            state <= RECORD;
                        end else if (send_records &&
                                     (state == HEADER || {1'b0, record_addr} + 9'd1 < result_count)) begin
                            if (state == RECORD) record_addr <= record_addr + 1'b1;
                            state <= GET_RECORD;
                        end else state <= CRC_HI;
                    end
                end
                GET_RECORD: state <= WAIT_RECORD;
                WAIT_RECORD: if (read_valid) begin
                    shift <= {40'd0, read_data[63:0], read_data[71:64]};
                    left <= 9;
                    state <= RECORD;
                end
                CRC_HI: if (accepted) state <= CRC_LO;
                CRC_LO: if (accepted) state <= FINISH;
                FINISH: if (accepted) state <= RECEIVE;
                default: state <= RECEIVE;
            endcase
        end
    end
endmodule
