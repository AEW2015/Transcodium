`timescale 1ns/1ps
// Four independently buffered entropy streams in CPR8-sized records.
module quad_mux (
    input logic [3:0] present,
    input logic clk, reset, skip_pilot,
    input logic [3:0] in_valid, in_first, in_last, in_key, in_abort,
    input logic [31:0] in_data,
    output logic [3:0] in_ready,
    input logic [63:0] frame_id, capture_ticks,
    output logic [67:0] byte_data,
    output logic byte_valid, byte_last, byte_key,
    input logic byte_ready,
    output logic [3:0] coarse,
    output logic error
);
    localparam integer MAX_RECORDS = 3854;
    logic [63:0] front [0:3];
    logic [4:0] head [0:3], tail [0:3];
    logic [5:0] count [0:3];
    logic [63:0] partial [0:3];
    logic [18:0] lengths [0:3];
    logic [3:0] done, keys;
    logic [12:0] records;
    logic [1:0] selected, rr;
    logic [3:0] lane;
    typedef enum logic [1:0] {HEADER, COPY, FOOTER} state_t;
    state_t state;
    wire retired = byte_valid && byte_ready && byte_last;
    wire advance = !byte_valid || byte_ready;
    // One completed picture determines the next picture's quantizers.
    // The unused high footer word now records the exact Q indices.
    // Profiles differ from the older fixed-Q transport to prevent silent misdecodes.
    always_ff @(posedge clk) begin
        if (reset) coarse <= 0;
        else if (retired && !error) begin
            if (lengths[0] >= 19'd32850) coarse[0] <= 1;
            else if (lengths[0] < 19'd24000) coarse[0] <= 0;
            if (lengths[1] >= 19'd24500) coarse[1] <= 1;
            else if (lengths[1] < 19'd17800) coarse[1] <= 0;
            if (lengths[2] >= 19'd16300) coarse[2] <= 1;
            else if (lengths[2] < 19'd11800) coarse[2] <= 0;
            if (lengths[3] >= 19'd8080) coarse[3] <= 1;
            else if (lengths[3] < 19'd5900) coarse[3] <= 0;
        end
    end
    logic found;
    logic [1:0] choice;
    integer i, j;
    always_comb begin
        found = 0;
        choice = rr;
        for (integer k = 0; k < 4; k = k + 1) begin
            if (!found && (count[(rr+k)%4] >= 16 || (done[(rr+k)%4] && count[(rr+k)%4] != 0))) begin
                choice = (rr+k)%4;
                found = 1;
            end
        end
        for (integer k = 0; k < 4; k = k + 1)
            in_ready[k] = !reset && !error && !done[k] && count[k] < 32;
    end
    // Synchronous look-ahead. HEADER doesn't dispatch until a complete
    // 16-word record (or its final partial record) has been published.
    // Keep presenting the current word while the downstream is stalled.
    for (genvar k=0;k<4;k++) begin : records_ram
        (* ram_style="block",syn_ramstyle="block_ram" *) logic [63:0] mem [0:31];
        wire pop = advance && state == COPY && selected == k && count[k]!=0;
        wire push = !(k == 3 && skip_pilot) && in_valid[k] && in_ready[k] && ((&lengths[k][2:0]) || in_last[k]);
        wire [4:0] addr = head[k] + 5'(pop);
        logic [63:0] word;
        always_comb begin
            word=partial[k];
            word[lengths[k][2:0]*8 +:8] = in_data[k*8+:8];
        end
        always_ff @(posedge clk) begin
            if(push) mem[tail[k]] <= word;
            front[k] <= mem[addr];
        end
    end
    always_ff @(posedge clk) begin : queues
        logic accept, put, take;
        logic [63:0] assembled;
        if (reset || retired) begin
            done <= 0;
            keys <= 0;
            error <= 0;
            for (i = 0; i < 4; i = i + 1) begin
                head[i] <= 0; tail[i] <= 0; count[i] <= 0;
                partial[i] <= 0; lengths[i] <= 0;
            end
        end else begin
            if (advance && state == HEADER && found && records == MAX_RECORDS) error <= 1;
            for (i = 0; i < 4; i = i + 1) begin
                accept = in_valid[i] && in_ready[i];
                put = !(i == 3 && skip_pilot) && accept && ((lengths[i][2:0] == 7) || in_last[i]);
                take = advance && state == COPY && selected == i && count[i] != 0;
                assembled = partial[i];
                assembled[lengths[i][2:0]*8 +: 8] = in_data[i*8 +: 8];
                if (accept) begin
                    if (in_abort[i] || (in_first[i] != (lengths[i] == 0))) error <= 1;
                    if (lengths[i] == 0) keys[i] <= in_key[i];
                    else if (keys[i] != in_key[i]) error <= 1;
                    lengths[i] <= lengths[i] + 1'b1;
                    partial[i] <= put ? 64'd0 : assembled;
                    if (in_last[i]) done[i] <= 1;
                end
                if (put) tail[i] <= tail[i] + 1'b1;
                if (take) head[i] <= head[i] + 1'b1;
                count[i] <= count[i] + put - take;
            end
        end
    end
    always_ff @(posedge clk) begin
        if (reset || retired) begin
            state <= HEADER; byte_valid <= 0; byte_last <= 0;
            byte_key <= 0; byte_data <= 0; lane <= 0; records <= 0; rr <= 0; selected <= 0;
        end else if (advance) begin
            byte_valid <= 0; byte_last <= 0;
            case (state)
                HEADER: begin
                    lane <= 0;
                    if (found && records < MAX_RECORDS && !error) begin
                        byte_valid <= 1;
                        // The regular 8-byte record header uses only its low
                        // byte. Opt in via CONFIG[8]. A final pilot record owns
                        // the remaining 1..128 bytes (0 encodes 128).
                        byte_data <= {4'd8, 62'd0, choice} + 68'd1;
                        if (capture_ticks[0] && !skip_pilot) begin
                            byte_data[63:24] <= {8'hd6, frame_id[31:0]};
                            byte_data[17] <= coarse[3];
                            byte_data[16] <= keys[3];
                            byte_data[15] <= choice == 3 && done[3] && count[3] <= 16;
                            byte_data[14:8] <= lengths[3][6:0];
                        end
                        selected <= choice;
                        rr <= choice + 1'b1;
                        records <= records + 1'b1;
                        state <= COPY;
                    end else if (!found && (&(done|~present)) && !error) begin
                        state <= FOOTER;
                    end
                end
                COPY: begin
                    byte_valid <= !error;
                    byte_data <= {4'd8, count[selected] != 0 ? front[selected] : 64'd0};
                    lane <= lane + 1'b1;
                    if (lane == 15) state <= HEADER;
                end
                FOOTER: begin
                    byte_valid <= !error;
                    byte_key <= &keys;
                    case (lane[2:0])
                        0: byte_data <= {4'd8, frame_id};
                        1: byte_data <= {4'd8, capture_ticks[63:2],2'b0};
                        2: byte_data <= {4'd8, 28'd0, keys, 32'd250000000};
                        3: byte_data <= {4'd8, 13'b0, lengths[1], 13'b0, lengths[0]};
                        4: byte_data <= {4'd8, 13'b0, lengths[3], 13'b0, lengths[2]};
                        5: byte_data <= {4'd8, 64'h0000004038525051};
                        6: byte_data <= {4'd8, 64'd0};
                        7: byte_data <= {4'd8,(coarse[3] ? 8'd160 : 8'd120),(coarse[2] ? 8'd160 : 8'd112),(coarse[1] ? 8'd160 : 8'd120),(coarse[0] ? 8'd160 : 8'd96),32'h37515642};
                    endcase
                    byte_last <= lane[2:0] == 7;
                    lane <= lane + 1'b1;
                end
                default: state <= HEADER;
            endcase
        end
    end
endmodule
