`define CENTER_DP13
`define SWITCH13
`define DIST10
`define SYNTHESIS
`define PIPE13
`define PRIMITIVE13
`timescale 1ns/1ps
// Keep a full 128-byte packet outside the combined writer so an upper
// packet already staged for TX cannot block pilot progress.
module pilot_packets (
    input logic clk, clear, enable, retire_enable,
    input logic word_valid,
    input logic [72:0] word_data,
    output logic word_ready, word_retire,
    input logic accepted,
    input logic [3:0] chunk,
    input logic [63:0] generation, frame_id,
    output logic pending, terminal_sent, overflow,
    output logic [14:0] block_index,
    output logic [31:0] header,
    output logic [127:0] body
);
    localparam logic [14:0] META = 15'd4096, FIRST = 15'd4097;
    logic [63:0] payload [0:15];
    (* syn_preserve = 1 *) logic staged_valid;
    logic [72:0] staged_word;
    wire take_word = word_valid && word_ready;
    wire pad_word = data_ready && data_last && fill != 0;

    always_ff @(posedge clk) begin
        staged_valid <= !clear && take_word;
        if (take_word) staged_word <= word_data;
    end

    // Only local state drives the array write enable. A coincident clear
    // may write a stale slot, but invalidates all ownership and publication.
    always_ff @(posedge clk) begin
        if (staged_valid || pad_word)
            payload[fill] <= staged_valid ? staged_word[63:0] : 64'd0;
    end
    logic [3:0] fill;
    logic data_ready, data_last, metadata;
    logic [16:0] length;
    logic [7:0] q;
    logic [5:0] offset;
    logic [255:0] descriptor;
    logic [191:0] window;

    // Separate admission from the array write. A full/terminal word
    // sets data_ready before the next eligible admission. No dependence
    // on fill or a staged last bit in the pilot FIFO retire cone.
    wire slot_ready = !data_ready && !metadata && !terminal_sent && !overflow && !staged_valid;
    assign word_ready = !clear && enable && slot_ready;
    assign word_retire = retire_enable && slot_ready;
    assign pending = (data_ready && (!data_last || fill == 0)) || metadata;
    assign offset = {chunk,2'b00} + 6'd1;
    // Each advance covers four completed writes. Only the final
    // metadata packet goes to META and permits the tag-30 fence.
    assign descriptor = {(data_last ? 32'h31543752 : 32'h31504752), 64'd0, 7'd0, q, length, frame_id, generation};
    assign header = metadata ? descriptor[31:0] : payload[0][31:0];

    always_comb begin
        body = 0;
        window = {payload[4'(offset[5:1]+2)], payload[4'(offset[5:1]+1)], payload[offset[4:1]]};
        if (metadata) begin
            for (int i=0; i<4; i++)
                if (int'(offset)+i < 8) body[i*32+:32] = descriptor[(int'(offset)+i)*32+:32];
        end else body = window[32+:128];
    end

    always_ff @(posedge clk) begin
        if (clear) begin
            fill <= 0;
            data_ready <= 0;
            data_last <= 0;
            metadata <= 0;
            terminal_sent <= 0;
            overflow <= 0;
            length <= 0;
            q <= 0;
            block_index <= FIRST;
        end else begin
            if (staged_valid) begin
                fill <= fill + 1'b1;
                length <= length + {14'b0,staged_word[71:69]} + 17'd1;
                q <= staged_word[68] ? 8'd160 : 8'd120;
                if (staged_word[72]) begin
                    data_last <= 1;
                end
                if ((&fill) || staged_word[72]) data_ready <= 1;
                if ((&length[15:7]) && (&fill) && !staged_word[72]) overflow <= 1;
            end
            // A short packet writes deterministic padding after the last word.
            if (pad_word) fill <= fill + 1'b1;
            if (accepted) begin
                data_ready <= 0;
                if (metadata) begin
                    metadata <= 0;
                    if (data_last) terminal_sent <= 1;
                    else block_index <= block_index + 1'b1;
                end else if (data_last) begin
                    metadata <= 1;
                    block_index <= META;
                end else begin
                    // All nonterminal data completions are a multiple of
                    // 128 bytes, so only two more bits select a group.
                    metadata <= length[8:7] == 2'b00;
                    block_index <= block_index + 1'b1;
                end
            end
        end
    end
endmodule
