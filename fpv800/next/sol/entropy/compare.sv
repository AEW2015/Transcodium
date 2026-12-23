`timescale 1ns/1ps
module compare(
    input logic clk,reset,start_valid,mode_valid,token_valid,finish,byte_ready,
    input logic [9:0] mode_address,
    input logic [3:0] mode_max,mode_symbol,
    output logic mode_ready,token_ready,start_ready,done,finish_ready,
    output logic byte_valid,byte_last,full,empty,push,pop,direct_read,bypass,forwarding
);
    logic [7:0] byte_data;
    logic error;
    wire coarse=1;
    wire chroma=mode_address[0];
    wire [2:0] token_kind=7;
    wire [4:0] token_context=0;
    wire [3:0] token_max=1;
    wire [3:0] token_symbol={3'b0,mode_symbol[0]};
    av1_residual_tile #(.MODE_SYNTAX(1),.NO_FLUSH_FAST_PATH(1),.RETIRE_NO_FLUSH_AT_COMMIT(1)) fresh(.*);
    wire start_ready0,token_ready0,mode_ready0,finish_ready0,done0,error0,byte_valid0,byte_last0;
    wire [7:0] byte_data0;
    old_av1_residual_tile #(.MODE_SYNTAX(1),.NO_FLUSH_FAST_PATH(1),.RETIRE_NO_FLUSH_AT_COMMIT(1)) prior(
       .start_ready(start_ready0),.token_ready(token_ready0),.mode_ready(mode_ready0),.finish_ready(finish_ready0),
       .done(done0),.error(error0),.byte_valid(byte_valid0),.byte_last(byte_last0),.byte_data(byte_data0),.*);
    assign full=fresh.full;
    assign empty=fresh.empty;
    assign push=fresh.push;
    assign pop=fresh.pop;
    assign bypass=fresh.first_word && pop;
    assign forwarding=fresh.lane.contexts.bypass;
    assign direct_read=fresh.lane.contexts.direct && pop;
    always_ff @(posedge clk) if(!reset) begin
        if({prior.issue,prior.wr,prior.rd,start_ready0,token_ready0,mode_ready0,finish_ready0,done0,error0,byte_valid0}!=
           {fresh.issue,fresh.wr,fresh.rd,start_ready,token_ready,mode_ready,finish_ready,done,error,byte_valid})
            $fatal(1,"handshake or pointer changed");
        if(error) $fatal(1,"invalid entropy operation");
        if(byte_valid && {byte_last,byte_data}!={byte_last0,byte_data0}) $fatal(1,"stream mismatch");
        if(fresh.issue && (fresh.command[18:0]!=prior.command ||
           fresh.command[27:19]!=fresh.base_of(prior.command[18:9]))) $fatal(1,"issued different command");
        if(fresh.write_pending && fresh.read_head && fresh.readable_wr[5:0]==fresh.next_head)
            $fatal(1,"read/write collision");
        if(fresh.issue && fresh.lane.contexts.source!=prior.lane.contexts.source)
            $fatal(1,"CDF base mismatch");
        if(fresh.lane.cdf_valid!=prior.lane.cdf_valid) $fatal(1,"CDF valid mismatch");
        if(fresh.lane.cdf_valid && {fresh.lane.fl,fresh.lane.fh,fresh.lane.symbol,fresh.lane.max_symbol}!=
                                   {prior.lane.fl,prior.lane.fh,prior.lane.symbol,prior.lane.max_symbol})
            $fatal(1,"CDF interval mismatch");
    end
endmodule
