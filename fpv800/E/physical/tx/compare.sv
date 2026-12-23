`timescale 1ns/1ps
// Compare the exact 146-bit queue and a FIFO scoreboard, including the
// actual parity and framing positions. No endpoint or DDR models.
module check_tx;
    reg clk=0, rst_n=0, in_valid=0, out_ready=0;
    reg [145:0] src=0, first=0, second=0;
    wire ra, rb, na, nb, va, vb;
    wire [145:0] da, db;
    reference_queue #(.WIDTH(146),.NATIVE_READY(1)) refq(
      .clk,.rst_n,.in_valid,.out_ready,.in_beat(src),
      .in_ready(ra),.in_ready_next(na),.out_valid(va),.out_beat(da));
    tlp_beat_queue #(.WIDTH(146),.NATIVE_READY(1),.TX_QUEUE(1)) testq(
      .clk,.rst_n,.in_valid,.out_ready,.in_beat(src),
      .in_ready(rb),.in_ready_next(nb),.out_valid(vb),.out_beat(db));
    integer i, j, seed=800, count=0, popcount=0, pushcount=0, stalled=0;
    integer full_stalls=0, simultaneous=0, resets=0, discarded=0;
    integer remain=0;
    reg held=0, push, pop, expected_next;
    reg [31:0] bits;
    reg [23:0] covers=0;
    initial begin
        #2;clk=1;#2;clk=0;
        for(i=0;i<100008;i=i+1) begin
            bits=$random(seed);
            rst_n=(i%571!=100)&&(i%563!=107);
            out_ready=(i<100000) ? ((i%457<45) ? 0 : (i%457<190 || bits[1])) : 1;
            if(!held || !rst_n) begin
                in_valid=(i<100000) && (i%457<190 || bits[4:3]!=0);
                src[127:0]={$random(seed),$random(seed),$random(seed),$random(seed)};
                for(j=0;j<16;j=j+1)src[128+j]=^src[j*8+:8];
                src[145]=(remain==0);
                if(remain==0 && in_valid)remain=1+bits[14:11];
                src[144]=(remain==1);
            end
            #1;
            if ({ra,na,va,da}!=={rb,nb,vb,db}) $fatal(1,"cycle %0d: baseline mismatch",i);
            if ((ra!==(count<2))||(va!==(count!=0))) $fatal(1,"flags %0d",i);
            if (va && da!==first) $fatal(1,"FIFO order %0d",i);
            push=ra && in_valid;
            pop=va && out_ready;
            covers[8*count+4*rst_n+2*in_valid+out_ready]=1;
            expected_next=na;
            held=rst_n && in_valid && !ra;
            if (!rst_n) begin
                resets=resets+1;
                discarded=discarded+count;
                count=0;
                remain=0;
            end else begin
                if (va && !out_ready) stalled=stalled+1;
                if (held) full_stalls=full_stalls+1;
                if (pop && push) simultaneous=simultaneous+1;
                if (pop) begin
                    first=second;
                    count=count-1;
                    popcount=popcount+1;
                end
                if (push) begin
                    if (count==0) first=src; else second=src;
                    count=count+1;
                    pushcount=pushcount+1;
                    remain=remain-1;
                end
            end
            #1;clk=1;#1;
            if (ra!==(count<2)||va!==(count!=0)||(rst_n && ra!==expected_next))
                $fatal(1,"next flags %0d",i);
            if ({ra,na,va,da}!=={rb,nb,vb,db}) $fatal(1,"postedge mismatch %0d",i);
            #1;clk=0;
        end
        if (count!=0 || popcount+discarded!=pushcount || covers!=24'hffffff)
            $fatal(1,"conservation or coverage: count=%0d covers=%06x",count,covers);
        $display("PASS cycles=%0d pushes=%0d pops=%0d stalled=%0d full_stalls=%0d concurrent=%0d resets=%0d flushed=%0d coverage=%06x",
            i,pushcount,popcount,stalled,full_stalls,simultaneous,resets,discarded,covers);
        $finish;
    end
endmodule
