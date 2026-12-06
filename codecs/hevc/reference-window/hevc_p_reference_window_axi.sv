// Fetch 4/5/8/9 clamped HEVC component samples from a committed packed I420
// surface. Each AXI request is one aligned 256-bit beat (ARLEN=0, ARSIZE=5,
// ARBURST=INCR). A window can cross into a second aligned beat.
module hevc_p_reference_window_axi #(
    parameter int WIDTH=3840, HEIGHT=2160, ADDR_WIDTH=33, ID_WIDTH=7,
    parameter logic [ID_WIDTH-1:0] AXI_ID='0,
    parameter int CACHE_LINES=2,
    parameter bit WIDE_INTEGER=0
) (
    input logic clk, rst, cancel, invalidate_surface,
    input logic [ADDR_WIDTH-1:0] surface_base,
    output logic idle,
    input logic req_valid,
    output logic req_ready,
    input logic [1:0] req_plane,
    input logic [143:0] req_x,
    input logic [15:0] req_y,
    input logic [8:0] req_mask,
    output logic rsp_valid,
    input logic rsp_ready,
    output logic [71:0] rsp_pixels,
    output logic rsp_error,
    output logic arvalid,
    input logic arready,
    output logic [ADDR_WIDTH-1:0] araddr,
    output logic [ID_WIDTH-1:0] arid,
    input logic rvalid, rlast,
    output logic rready,
    input logic [1:0] rresp,
    input logic [ID_WIDTH-1:0] rid,
    input logic [255:0] rdata
);
    localparam int LUMA=WIDTH*HEIGHT, FRAME_BYTES=LUMA*3/2, LINE_BITS=ADDR_WIDTH-5;
    localparam int OFFSET_BITS=$clog2(FRAME_BYTES);
    localparam int BANK_LINES=CACHE_LINES/2;
    localparam int BANK_INDEX_BITS=BANK_LINES > 1 ? $clog2(BANK_LINES) : 1;
    typedef enum logic [2:0] {IDLE, ADDRESS_CALC, LOOKUP, ADDRESS, DATA, RESPONSE} state_t;
    state_t state;
    logic aborted, read_error, crosses;
    logic [OFFSET_BITS-1:0] row_offset;
    logic [ADDR_WIDTH-1:0] base;
    logic [15:0] first_x;
    logic [8:0] mask, second_word;
    logic [4:0] lane[9];
    logic [LINE_BITS-1:0] line, fill_line;
    logic [BANK_INDEX_BITS-1:0] row_index;
    logic filling_second, needs_second_fill;
    logic [1:0] bank_hit;
    logic [255:0] bank_word[2];
    logic [7:0] selected_sample[9];

    initial begin
        if(WIDTH<64 || WIDTH%64!=0 || HEIGHT<8 || HEIGHT%8!=0 || OFFSET_BITS>=ADDR_WIDTH)
            $error("packed I420 reference requires aligned rows and a representable physical surface");
        if(CACHE_LINES!=2 && CACHE_LINES!=8 && CACHE_LINES!=16 && CACHE_LINES!=32)
            $error("the reference cache supports 2, 8, 16 or 32 lines");
    end

    function automatic logic [BANK_INDEX_BITS-1:0] bank_index(
        input logic [LINE_BITS-1:0] word_address,
        input logic [BANK_INDEX_BITS-1:0] row
    );
        // For UHD, the luma and chroma row advances are 120 and 60 beats.
        // Their bank-relative advances are even, so the row parity in the
        // low index bit separates same-column reads on neighboring rows.
        return BANK_LINES == 1 ? '0 : (BANK_INDEX_BITS'(word_address >> 1) ^ row);
    endfunction

    wire flush=cancel || invalidate_surface;
    wire four_integer=req_mask==9'h00f;
    wire eight_integer=WIDE_INTEGER && req_mask==9'h0ff;
    wire chroma=req_plane!=0;
    wire [15:0] picture_width=chroma ? 16'(WIDTH/2) : 16'(WIDTH);
    wire [15:0] picture_height=chroma ? 16'(HEIGHT/2) : 16'(HEIGHT);
    wire mask_ok=four_integer || eight_integer || req_mask==(chroma ? 9'h01f : 9'h1ff);
    wire [15:0] last_x=four_integer ? req_x[63:48] : eight_integer ? req_x[127:112] :
                                     (chroma ? req_x[79:64] : req_x[143:128]);
    wire [8:0] x_ok;
    wire legal_req=mask_ok && req_plane!=3 && req_y<picture_height && (&x_ok) &&
                   surface_base[4:0]==0 && surface_base<=({ADDR_WIDTH{1'b1}}-ADDR_WIDTH'(FRAME_BYTES-1));
    wire [OFFSET_BITS-1:0] row_y=OFFSET_BITS'(req_y)*OFFSET_BITS'(WIDTH);
    wire [OFFSET_BITS-1:0] row_chroma=OFFSET_BITS'(req_y)*OFFSET_BITS'(WIDTH/2) +
                                    (req_plane==1 ? OFFSET_BITS'(LUMA) : OFFSET_BITS'(5*LUMA/4));
    wire [LINE_BITS-1:0] next_line=line+1'b1;
    wire first_hit=bank_hit[line[0]];
    wire next_hit=bank_hit[!line[0]];
    wire [255:0] first_word=bank_word[line[0]];
    wire [255:0] follow_word=bank_word[!line[0]];
    // Forward the retiring read into the registered window. The other word
    // keeps its cached value because consecutive beats map to opposite banks.
    wire [255:0] sample_first=state==DATA && !filling_second ? rdata : first_word;
    wire [255:0] sample_follow=state==DATA && filling_second ? rdata : follow_word;
    wire bad_response=rresp!=0 || rid!=AXI_ID || !rlast;
    wire fill=state==DATA && rvalid && !bad_response && !read_error && !aborted && !flush;
    wire [BANK_INDEX_BITS-1:0] fill_index=bank_index(fill_line,row_index);

    // Keep parity as its own bank select. Adjacent lines never evict one
    // another, including at a hash boundary, and each bank has one read port.
    for(genvar bank=0;bank<2;bank++) begin : cache
        logic [BANK_LINES-1:0] valid;
        logic [LINE_BITS-2:0] tags[BANK_LINES];
        logic [255:0] data[BANK_LINES];
        wire [LINE_BITS-1:0] lookup_line=line[0] == 1'(bank) ? line : next_line;
        wire [BANK_INDEX_BITS-1:0] lookup_index=bank_index(lookup_line,row_index);
        assign bank_hit[bank]=valid[lookup_index] && tags[lookup_index]==lookup_line[LINE_BITS-1:1];
        assign bank_word[bank]=data[lookup_index];

        always_ff @(posedge clk) begin
            if(rst || flush) valid<='0;
            else if(fill && fill_line[0] == 1'(bank)) begin
                valid[fill_index]<=1;
                tags[fill_index]<=fill_line[LINE_BITS-1:1];
                data[fill_index]<=rdata;
            end
        end
    end

    for(genvar i=0;i<9;i++) begin : lanes
        wire [15:0] x=req_x[16*i+:16];
        if(i==0) assign x_ok[i]=x<picture_width;
        else begin : validate_lane
            wire [15:0] prev_x=req_x[16*(i-1)+:16];
            wire clamped=x==prev_x && (x==0 || x==picture_width-1'b1);
            assign x_ok[i]=!req_mask[i] || (x<picture_width && (x==prev_x+1'b1 || clamped));
        end
        assign selected_sample[i]=second_word[i] ? sample_follow[8*lane[i]+:8] : sample_first[8*lane[i]+:8];
        always_ff @(posedge clk) begin
            if(req_valid && req_ready) begin
                lane[i]<=x[4:0];
                second_word[i]<=x[5]!=req_x[5];
            end
        end
    end

    assign idle=state==IDLE;
    assign req_ready=idle && !rst && !flush;
    assign rsp_valid=state==RESPONSE && !rst && !flush;
    assign arvalid=state==ADDRESS && !rst;
    assign araddr={fill_line,5'b0};
    assign arid=AXI_ID;
    assign rready=state==DATA && !rst;

    // Keep an asserted AR stable until it is accepted, even when its
    // consumer is canceled. Then drain every R beat through RLAST.
    always_ff @(posedge clk) begin
        if(rst) begin
            state<=IDLE;
            aborted<=0;
            read_error<=0;
        end else begin
            if(flush) begin
                if(state==ADDRESS || state==DATA) aborted<=1;
            end
            case(state)
                IDLE: if(req_valid && req_ready) begin
                    aborted<=0;
                    rsp_error<=!legal_req;
                    if(legal_req) begin
                        base<=surface_base;
                        row_offset<=chroma ? row_chroma : row_y;
                        row_index<=BANK_INDEX_BITS'(req_y);
                        first_x<=req_x[15:0];
                        crosses<=last_x[5]!=req_x[5];
                        mask<=req_mask;
                        state<=ADDRESS_CALC;
                    end else begin
                        rsp_pixels<=0;
                        state<=RESPONSE;
                    end
                end
                ADDRESS_CALC: if(flush) state<=IDLE;
                else begin
                    line<=base[ADDR_WIDTH-1:5]+LINE_BITS'(row_offset[OFFSET_BITS-1:5])+LINE_BITS'(first_x[15:5]);
                    state<=LOOKUP;
                end
                LOOKUP: if(flush) state<=IDLE;
                else if(!first_hit || (crosses && !next_hit)) begin
                    fill_line<=first_hit ? next_line : line;
                    filling_second<=first_hit;
                    needs_second_fill<=!first_hit && crosses && !next_hit;
                    state<=ADDRESS;
                end else begin
                    for(int i=0;i<9;i++) rsp_pixels[8*i+:8]<=mask[i] ? selected_sample[i] : 8'd0;
                    state<=RESPONSE;
                end
                ADDRESS: if(arready) begin
                    read_error<=0;
                    state<=DATA;
                end
                DATA: if(rvalid) begin
                    if(rlast) begin
                        if(aborted || flush) state<=IDLE;
                        else if(bad_response || read_error) begin
                            rsp_pixels<=0;
                            rsp_error<=1;
                            state<=RESPONSE;
                        end else if(needs_second_fill) begin
                            fill_line<=next_line;
                            filling_second<=1;
                            needs_second_fill<=0;
                            state<=ADDRESS;
                        end else begin
                            for(int i=0;i<9;i++) rsp_pixels[8*i+:8]<=mask[i] ? selected_sample[i] : 8'd0;
                            state<=RESPONSE;
                        end
                    end else read_error<=1;
                end
                RESPONSE: if(flush || rsp_ready) state<=IDLE;
                default: state<=IDLE;
            endcase
        end
    end
endmodule
