// Pipelined four-bank/three-group line reservation. No AXI or pipeline CDC.
// Each accepted token updates all enabled row banks atomically. Two slots per
// bank/group represent the current expected line and its logical successor.
module p4v2_four_bank_window #(
    parameter int INITIAL_COLUMN=0,
    parameter int LINE_BITS=17,
    parameter int WORKERS=4,
    localparam int OWNER_BITS=$clog2(WORKERS)
) (
    input logic clk,rst,start,finish,cancel,
    input logic [31:0] expected_bytes, expected_lines,
    input logic [WORKERS-1:0] in_valid,
    output logic [WORKERS-1:0] in_ready,
    input logic [23:0] in_offset [WORKERS],
    input logic [3:0] in_count [WORKERS],
    input logic [31:0] in_data [WORKERS],
    input logic [2:0] in_row [WORKERS],
    output logic out_valid,
    input logic out_ready,
    output logic [LINE_BITS-1:0] out_line,
    output logic [1:0] out_bank,out_group,
    output logic [255:0] out_data,
    output logic fault,done,pending
);
    localparam int UV_BASE=1920*1080, FRAME_BYTES=UV_BASE*3/2;
    // Predecode each FIFO head independently. No path from a FIFO RAM
    // output through the reservation priority encoder on the same edge.
    typedef logic [LINE_BITS-1:0] line_t;
    logic active,finishing;
    logic [WORKERS-1:0] valid_q, shape_q, accept, allowed, bad, choose;
    logic [1:0] group_q[WORKERS];
    logic [OWNER_BITS-1:0] prefer[3];
    logic [3:0] enabled_q[WORKERS], count_q[WORKERS];
    logic [7:0] pixel_q[WORKERS][4];
    line_t line_q[WORKERS][4];
    // One registered byte select per destination. Each mask reduction
    // uses only its local group. A worker can target exactly one group.
    logic [31:0] local_byte_q[WORKERS][3];
    logic [31:0] accepted_bytes, retired_lines;
    line_t current[4][3], successor_q[4][3];
    logic [5:0] next_column[4][3];
    logic [31:0] mask[4][3][2];
    logic [1:0] full_q[4][3];
    // Keep the finish check independent of the 24 wide byte masks.
    (* preserve, dont_retime *) logic [1:0] occupied_q[4][3];
    logic [255:0] data[4][3][2];
    logic [2:0][3:0] write_bank_q, write_bank;
    logic write_publish_q;
    logic write_parity_q[3];
    logic [31:0] write_byte_q[3];
    logic [3:0] write_count_q[3];
    logic [7:0] write_pixel_q[3][4];
    logic [11:0] eligible, grant, selected;
    logic [11:0] output_forward_mask;
    logic input_bad, retire, any_partial, all_empty;

    function automatic line_t initial_line(input int bank, input int group);
        return line_t'((group==2 ? UV_BASE/32 : 0)+(group==1 ? bank+4 : bank)*60+INITIAL_COLUMN);
    endfunction
    function automatic line_t advance(input line_t line, input logic [5:0] col, input int group);
        if(col==59) return line + (group==2 ? line_t'(181) : line_t'(421));
        return line+1'b1;
    endfunction
    function automatic logic [5:0] inc_col(input logic [5:0] col);
        return col==59 ? 0 : col+1'b1;
    endfunction

    assign pending=(|valid_q) || (|write_bank);
    assign accept=in_valid & in_ready;
    always_ff @(posedge clk) begin
        if (rst || !active || fault || cancel || input_bad) valid_q<=0;
        else valid_q <= (valid_q & ~choose) | accept;
        for(int l=0;l<WORKERS;l++) if(accept[l]) begin
            logic uv;
            uv=in_offset[l]>=24'(UV_BASE);
            shape_q[l]<=uv ? (in_count[l]==2 && !in_row[l][0] && in_offset[l]<24'(FRAME_BYTES-1920)) :
                             (in_count[l]==4 && in_row[l][1:0]==0 && in_offset[l]<24'(UV_BASE-5760));
            group_q[l]<=uv ? 2'd2 : {1'b0,in_row[l][2]};
            count_q[l]<=in_count[l];
            for(int g=0;g<3;g++)
                local_byte_q[l][g]<=((uv ? 2'd2 : {1'b0,in_row[l][2]})==2'(g))
                                  ? (32'd1<<in_offset[l][4:0]) : 32'd0;
            for(int b=0;b<4;b++) begin
                logic [1:0] sample;
                sample=2'(b)-in_row[l][1:0];
                enabled_q[l][b]<=!uv || sample<2;
                pixel_q[l][b]<=in_data[l][8*sample+:8];
                line_q[l][b]<=line_t'(in_offset[l]>>5)+line_t'(60)*line_t'(sample);
            end
        end
    end

    // Each advance is odd, so the current and successor lines always
    // have different parity. Only those two lines may acquire a byte.
    // Retirement clears the old parity before it can be allocated again.
    // Check the pending write as well as state already in the banks.
    // Keep bank/group checks independent so the arbiter sees a parallel
    // reduction. No lane's later comparison depends on an earlier result.
    for(genvar l=0;l<WORKERS;l++) begin: lane_checks
        logic [11:0] blocked, invalid;
        // A pending group has one byte position for all its enabled banks.
        // Compare once per lane and group. Bank and parity still qualify it.
        logic [2:0] pending_overlap;
        for(genvar g=0;g<3;g++) begin: pending_checks
            assign pending_overlap[g]=|(local_byte_q[l][g] & write_byte_q[g]);
        end
        for(genvar b=0;b<4;b++) begin: bank_checks
            for(genvar g=0;g<3;g++) begin: group_checks
                wire check_bank=valid_q[l] && enabled_q[l][b] && group_q[l]==2'(g);
                wire same_line=line_q[l][b]==current[b][g] || line_q[l][b]==successor_q[b][g];
                wire [31:0] occupied=mask[b][g][line_q[l][b][0]];
                wire pending_bank=write_bank[g][b] &&
                                  write_parity_q[g]==line_q[l][b][0];
                wire duplicate=(|(local_byte_q[l][g] & occupied)) ||
                               (pending_bank && pending_overlap[g]);
                assign blocked[b*3+g]=check_bank && !same_line;
                assign invalid[b*3+g]=check_bank &&
                    (same_line ? duplicate : (line_q[l][b]<current[b][g]));
            end
        end
        assign allowed[l]=valid_q[l] && !(|blocked);
        assign bad[l]=valid_q[l] && (!shape_q[l] || (|invalid));
    end
    assign input_bad=|bad;

    // Carry the transaction-wide veto across the same edge as the bank
    // selection. Only the qualified bank bits are visible to consumers.
    always_ff @(posedge clk)
        write_publish_q<=!(rst || !active || fault || input_bad ||
                           cancel || finish || finishing);
    assign write_bank=write_bank_q & {12{write_publish_q}};

    // One arbitrator per independent 4-row destination group. An input token targets
    // exactly one group, even when its four vertical samples touch every bank.
    logic [WORKERS-1:0] pick[3];
    for (genvar g=0;g<3;g++) begin: group_arb
        logic [WORKERS-1:0] requests, forward, candidates;
        logic [3:0] selected_bank, selected_count;
        logic selected_parity;
        logic [31:0] selected_byte;
        logic [7:0] selected_pixel[4];
        always_comb begin
            for (int l=0;l<WORKERS;l++)
                requests[l]=allowed[l] && group_q[l]==2'(g);
            forward=requests & ({WORKERS{1'b1}} << prefer[g]);
            candidates=(|forward) ? forward : requests;
            pick[g]=candidates & (~candidates + WORKERS'(1));
        end
        always_comb begin
            selected_bank=0; selected_parity=0; selected_byte=0; selected_count=0;
            for(int b=0;b<4;b++) selected_pixel[b]=0;
            for(int l=0;l<WORKERS;l++) begin
                selected_bank|=enabled_q[l] & {4{pick[g][l]}};
                selected_parity|=line_q[l][0][0] & pick[g][l];
                selected_byte|=local_byte_q[l][g] & {32{pick[g][l]}};
                selected_count|=count_q[l] & {4{pick[g][l]}};
                for(int b=0;b<4;b++) selected_pixel[b]|=pixel_q[l][b] & {8{pick[g][l]}};
            end
        end
        always_ff @(posedge clk) begin
            write_parity_q[g]<=selected_parity;
            write_byte_q[g]<=selected_byte;
            write_count_q[g]<=selected_count;
            for(int b=0;b<4;b++) write_pixel_q[g][b]<=selected_pixel[b];
            write_bank_q[g]<=selected_bank;

            if(rst || !active) prefer[g]<=0;
            else if(!fault && !input_bad && !cancel && !finish && !finishing)
                for(int l=0;l<WORKERS;l++) if(pick[g][l])
                    prefer[g]<=l==WORKERS-1 ? '0 : OWNER_BITS'(l+1);
        end
        `ifndef SYNTHESIS
        always_ff @(posedge clk) if (!rst && active) begin
            assert ($onehot0(pick[g]) && int'(prefer[g]) < WORKERS);
            assert ((pick[g] & ~requests) == '0);
            if (|write_bank[g]) assert (write_count_q[g] == (g==2 ? 2 : 4));
        end
        `endif
    end

    assign choose=pick[0] | pick[1] | pick[2];
    always_comb begin
        in_ready=0;
        if(active&&!finishing&&!finish&&!fault&&!cancel)
            in_ready=~valid_q | choose;
    end
    // Up to ten bytes can commit in a clock. Accumulate only published writes.
    logic [3:0] commit_bytes;
    always_comb begin
        commit_bytes=0;
        for(int g=0;g<3;g++)
            if(|write_bank[g]) commit_bytes=commit_bytes+write_count_q[g];
    end
    always_ff @(posedge clk) begin
        if(rst || !active) accepted_bytes<=0;
        else if(|write_bank) accepted_bytes<=accepted_bytes+32'(commit_bytes);
    end
    `ifndef SYNTHESIS
    always_ff @(posedge clk) if (!rst && active) begin
        assert ((pick[0] & pick[1]) == '0 && (pick[0] & pick[2]) == '0 && (pick[1] & pick[2]) == '0);
        assert (commit_bytes <= 10);
    end
    `endif

    // Arbitrate on registered fullness, with a predecoded rotating priority.
    // Pick the lowest forward request or, when empty, the lowest request.
    logic [11:0] forward;
    assign forward=eligible & output_forward_mask;
    for(genvar i=0;i<12;i++) begin: retire_pick
        if(i==0)
            assign selected[i]=forward[i] || (!(|forward) && eligible[i]);
        else
            assign selected[i]=(forward[i] && !(|forward[i-1:0])) ||
                               (!(|forward) && eligible[i] && !(|eligible[i-1:0]));
    end
    always_comb begin
        any_partial=0; all_empty=1;
        for(int b=0;b<4;b++) for(int g=0;g<3;g++) begin
            eligible[b*3+g]=full_q[b][g][current[b][g][0]];
            for(int q=0;q<2;q++) if(occupied_q[b][g][q]) begin
                all_empty=0;
                if(!full_q[b][g][q]) any_partial=1;
            end
        end
    end
    // Retire the physical slot independently of the wide input
    // checks. On a bad lane the transaction faults on this same edge,
    // so no new output is published until reset. A stalled output is
    // never overwritten, even on a bad lane.
    assign retire=active && !fault && !cancel && (|grant) && (!out_valid || out_ready);
    assign done=active && ((fault&&!out_valid) ||
        (finishing&&!out_valid&&!pending&&all_empty&&retired_lines==expected_lines));
    always_ff @(posedge clk) begin
        if(rst || (start&&!active)) begin
            active<=!rst;
            finishing<=0; fault<=0; out_valid<=0; output_forward_mask<=12'hfff; retired_lines<=0; grant<=0;
        end else if(active) begin
            if(out_valid && out_ready) begin out_valid<=0; retired_lines<=retired_lines+1'b1; end
            if(cancel || input_bad) fault<=1;
            // The parent observes pending and never finishes before the
            // last buffered token and pending write have both drained.
            if(finish && !fault) begin
                finishing<=1;
                if(pending || accepted_bytes!=expected_bytes || any_partial) fault<=1;
            end
            if(!(|grant)) grant<=selected;
            if(retire) begin
                grant<=0;
                out_valid<=!input_bad;
                for(int b=0;b<4;b++) for(int g=0;g<3;g++)
                    if(grant[b*3+g]) output_forward_mask<=12'hfff << ((b*3+g+1)%12);
            end
        end
    end

    // Initialize private banks while idle. Reset drops active and published
    // validity on the original edge; the next start primes every slot while
    // the previous active value is still low.
    for(genvar b=0;b<4;b++) begin: bank_state
        for(genvar g=0;g<3;g++) begin: group_state
            wire take_line=retire && grant[b*3+g];
            always_ff @(posedge clk) begin
                if(!active) begin
                    current[b][g]<=initial_line(b,g);
                    successor_q[b][g]<=advance(initial_line(b,g),6'(INITIAL_COLUMN),g);
                    next_column[b][g]<=inc_col(6'(INITIAL_COLUMN));
                end else if(take_line) begin
                    current[b][g]<=successor_q[b][g];
                    successor_q[b][g]<=advance(successor_q[b][g],next_column[b][g],g);
                    next_column[b][g]<=inc_col(next_column[b][g]);
                end
            end
            for(genvar q=0;q<2;q++) begin: parity_state
                wire [31:0] updated_mask=mask[b][g][q] | write_byte_q[g];
                always_ff @(posedge clk) begin
                    if(!active) begin
                        mask[b][g][q]<=0;
                        full_q[b][g][q]<=0;
                        occupied_q[b][g][q]<=0;
                    end else if(write_bank[g][b] && write_parity_q[g]==1'(q)) begin
                        mask[b][g][q]<=updated_mask;
                        full_q[b][g][q]<=&updated_mask;
                        occupied_q[b][g][q]<=occupied_q[b][g][q] || (|write_byte_q[g]);
                    end else if(take_line && current[b][g][0]==1'(q)) begin
                        mask[b][g][q]<=0;
                        full_q[b][g][q]<=0;
                        occupied_q[b][g][q]<=0;
                    end
                end
            end
        end
    end

    // The published out_valid flop already blocks reset and bad-token
    // output. Leave the private read data mux out of its control cone.
    always_ff @(posedge clk) begin
        for(int b=0;b<4;b++) for(int g=0;g<3;g++) if(retire && grant[b*3+g]) begin
            out_line<=current[b][g]; out_bank<=2'(b); out_group<=2'(g);
            out_data<=data[b][g][current[b][g][0]];
        end
    end

    // Wide write enables depend only on registered bank and byte selects.
    for(genvar b=0;b<4;b++) begin: wb
        for(genvar g=0;g<3;g++) begin: wg
            for(genvar q=0;q<2;q++) begin: wq
                always_ff @(posedge clk) begin
                    if(write_bank[g][b] && write_parity_q[g]==1'(q))
                        for(int j=0;j<32;j++) if(write_byte_q[g][j])
                            data[b][g][q][8*j+:8]<=write_pixel_q[g][b];
                end
            end
        end
    end
endmodule
