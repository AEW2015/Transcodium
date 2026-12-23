    // F consumes row-order pairs, but writes the new picture in Morton order.
    // Memorise one small check per pair (no pixels) in two distinct banks.
    // A missing refresh or a changed pair fails before the tile is released.
    (* ram_style="block", syn_ramstyle="block_ram" *) logic [31:0] pair_checks[0:2047];
    logic [31:0] expected_check;
    logic [127:0] pair_r,pair_w;
    logic [9:0] pair_index;
    logic [5:0] word_index;
    logic tag_bank;
    wire start_tag=frame_valid && frame_ready;
    wire accept_w=wr_ready && wr_valid;
    wire accept_r=ref_ready && ref_valid;
    wire [127:0] new_pair_w=fold(word_index==0 ? 128'b0 : pair_w,wr_data);
    wire [127:0] new_pair_r=fold(pair_left==34 ? 128'b0 : pair_r,ref_data);
    function automatic [31:0] compact_check(input [127:0] v);
        compact_check=v[31:0]^v[63:32]^v[95:64]^v[127:96];
    endfunction
    logic check_pending,save_pending;
    logic [10:0] save_address;
    always_ff @(posedge codec_clk) begin
        if(pair_accept) expected_check<=pair_checks[{tag_bank,pair_id}];
        if(save_pending) pair_checks[save_address]<=compact_check(pair_w);
        if(accept_w) pair_w<=new_pair_w;
        if(accept_r) pair_r<=new_pair_r;
        if(accept_w && word_index==33) save_address<={~tag_bank,pair_index};
    end
    always_ff @(posedge codec_clk or negedge c_n) begin
        if(!c_n) begin
            tag_bank<=0; pair_index<=0; word_index<=0;
            check_pending<=0; save_pending<=0; pair_checks_ok<=0;
        end else begin
            if(commit_done) tag_bank<=~tag_bank;
            check_pending<=accept_r && pair_left==1;
            save_pending<=accept_w && word_index==33;
            if(start_tag) begin pair_index<=0; word_index<=0; pair_checks_ok<=1; end
            else begin
                if(check_pending && compact_check(pair_r)!=expected_check)
                    pair_checks_ok<=0;
                if(accept_w) begin
                    if(word_index==33) begin word_index<=0; pair_index<=pair_index+1'b1; end
                    else word_index<=word_index+1'b1;
                end
            end
        end
    end
