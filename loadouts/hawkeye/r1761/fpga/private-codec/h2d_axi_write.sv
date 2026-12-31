// One AXI ID keeps write responses in issue order. A host abort closes the
// admission epoch and drains all accepted stores without resetting the AXI
// interconnect. Hard reset must also reset the AXI slave/interconnect.
module p4v2_h2d_axi_write #(
    parameter logic [6:0] AXI_ID = 7'd0,
    parameter int MAX_PENDING_B = 8
) (
    input  logic clk, memory_clk, rst, host_abort,
    output logic session_reset, idle, faulted,
    input  logic store_valid,
    output logic store_ready,
    input  logic [32:0] store_address,
    input  logic [255:0] store_data,
    output logic store_retired, store_error,
    output logic awvalid,
    input  logic awready,
    output logic [32:0] awaddr,
    output logic [6:0] awid,
    output logic [7:0] awlen,
    output logic [2:0] awsize,
    output logic [1:0] awburst,
    output logic wvalid,
    input  logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    output logic wlast,
    input  logic bvalid,
    output logic bready,
    input  logic [6:0] bid,
    input  logic [1:0] bresp
);
    localparam int STORE_DEPTH=16, RESPONSE_DEPTH=32;
    localparam int HOST_COUNT_WIDTH=$clog2(STORE_DEPTH+RESPONSE_DEPTH+MAX_PENDING_B+1);
    localparam int MEM_COUNT_WIDTH=$clog2(MAX_PENDING_B+1);

    (* ASYNC_REG="TRUE",preserve,dont_merge,dont_retime *)
    logic [2:0] host_release, memory_release;
    always_ff @(posedge clk or posedge rst)
        if(rst) host_release<=0;
        else host_release<={host_release[1:0],1'b1};
    always_ff @(posedge memory_clk or posedge rst)
        if(rst) memory_release<=0;
        else memory_release<={memory_release[1:0],1'b1};
    wire host_reset_n=host_release[2];
    wire memory_reset_n=memory_release[2];

    logic request_ready, request_valid, pair_accepted;
    logic response_ready, response_valid, response_error;
    (* preserve,dont_merge,dont_retime *) logic response_stage_valid, response_stage_error;
    logic aborting;
    logic [HOST_COUNT_WIDTH-1:0] stores_pending;
    logic [MEM_COUNT_WIDTH-1:0] pending_b;
    logic aw_sent, w_sent;
    wire accept_store=store_valid && store_ready;
    wire forward_response=host_reset_n && !host_abort && !aborting && response_valid;
    assign session_reset=!host_reset_n || host_abort || aborting;
    assign idle=host_reset_n && stores_pending==0 && !response_stage_valid;
    assign store_ready=request_ready && !session_reset && !faulted && !store_error;
    assign store_error=!session_reset && response_stage_valid && response_stage_error;
    assign store_retired=!session_reset && response_stage_valid && !response_stage_error;

    // Keep the response RAM data out of the same-cycle requester fault and
    // AXI admission logic. A captured B remains part of the idle fence until
    // its outcome has reached the requester.
    always_ff @(posedge clk or negedge host_reset_n) begin
        if(!host_reset_n) begin
            response_stage_valid<=0;
            response_stage_error<=0;
        end else begin
            response_stage_valid<=forward_response;
            if(forward_response) response_stage_error<=response_error;
        end
    end

    p4v2_native_stream_async_fifo #(.WIDTH(289),.DEPTH(STORE_DEPTH)) stores (
        .w_clk(clk),.w_reset_n(host_reset_n),.w_valid(accept_store),.w_ready(request_ready),
        .w_data({store_address,store_data}),.w_credits(),.w_all_returned(),
        .r_clk(memory_clk),.r_reset_n(memory_reset_n),.r_valid(request_valid),.r_ready(pair_accepted),
        .r_data({awaddr,wdata}),.r_available()
    );
    wire accept_response=bvalid && bready;
    p4v2_native_stream_async_fifo #(.WIDTH(1),.DEPTH(RESPONSE_DEPTH)) responses (
        .w_clk(memory_clk),.w_reset_n(memory_reset_n),.w_valid(accept_response),.w_ready(response_ready),
        .w_data(bid!=AXI_ID || bresp!=0),.w_credits(),.w_all_returned(),
        .r_clk(clk),.r_reset_n(host_reset_n),.r_valid(response_valid),.r_ready(host_reset_n),
        .r_data(response_error),.r_available()
    );

    // The FIFO head is held until both AW and W handshake; each channel may
    // finish first. Its B slot is available from the time either is launched.
    wire issue_head=request_valid && pending_b<MEM_COUNT_WIDTH'(MAX_PENDING_B);
    assign awvalid=issue_head && !aw_sent;
    assign wvalid=issue_head && !w_sent;
    wire aw_fire=awvalid && awready, w_fire=wvalid && wready;
    assign pair_accepted=issue_head && (aw_sent || aw_fire) && (w_sent || w_fire);
    assign bready=memory_reset_n && pending_b!=0 && response_ready;
    assign awid=AXI_ID;
    assign awlen=0;
    assign awsize=3'd5;
    assign awburst=2'b01;
    assign wstrb='1;
    assign wlast=1'b1;

    always_ff @(posedge memory_clk or negedge memory_reset_n) begin
        if(!memory_reset_n) begin
            aw_sent<=0;
            w_sent<=0;
            pending_b<=0;
        end else begin
            aw_sent<=!pair_accepted && (aw_sent || aw_fire);
            w_sent<=!pair_accepted && (w_sent || w_fire);
            case({pair_accepted,accept_response})
                2'b10: pending_b<=pending_b+1'b1;
                2'b01: pending_b<=pending_b-1'b1;
                default: ;
            endcase
        end
    end

    always_ff @(posedge clk or negedge host_reset_n) begin
        if(!host_reset_n) begin
            aborting<=0;
            faulted<=0;
            stores_pending<=0;
        end else begin
            case({accept_store,response_valid})
                2'b10: stores_pending<=stores_pending+1'b1;
                2'b01: stores_pending<=stores_pending-1'b1;
                default: ;
            endcase
            if(host_abort) begin
                aborting<=1;
                faulted<=0;
            end else if(aborting) begin
                if(idle) aborting<=0;
            end else if(store_error) faulted<=1;
        end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff(!host_reset_n)
                     response_valid |-> stores_pending!=0);
    assert property (@(posedge clk) disable iff(!host_reset_n)
                     accept_store |-> store_address[4:0]==0);
`endif
endmodule
