    // Buffer complete entropy commands. The CDF bank sees exactly the
    // submitted order, while sign runs and loading the next plane can
    // overlap the arithmetic writer. The final flush waits for both stages.
    (* ram_style = "distributed" *) logic [18:0] commands [0:63];
    logic [6:0] rd, wr;
    wire empty = rd == wr;
    wire full = (rd[5:0] == wr[5:0]) && (rd[6] != wr[6]);
    wire enabled = !reset && !error && state == CODING;
    wire offer = using_mode || token_valid;
    wire push = enabled && offer && !full;
    wire issue = enabled && !empty;
    wire [18:0] command = commands[rd[5:0]];
    assign start_ready = !reset && state == IDLE;
    assign token_ready = enabled && !full && !using_mode;
    assign mode_ready = MODE_SYNTAX && enabled && !full;
    assign finish_ready = enabled && !offer && empty && lane_finish_ready;

    always_ff @(posedge clk) begin
        if (reset || state == START) begin
            wr <= 0;
            rd <= 0;
        end else begin
            if (push) begin
                commands[wr[5:0]] <= {address, using_mode ? mode_symbol : token_symbol,
                                      using_mode ? mode_max : token_max, using_mode || token_kind != 3'd7};
                wr <= wr + 1'b1;
            end
            if (issue && lane_ready) rd <= rd + 1'b1;
        end
    end
