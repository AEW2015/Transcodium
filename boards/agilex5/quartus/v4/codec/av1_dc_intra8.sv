// Autonomous 8x8 Main-profile key-picture encoder. Accepts 64 Y, 16 U,
// then 16 V bytes in planar order. It chooses one quantized DC per plane.
// Each output access unit contains its temporal delimiter, sequence and frame.
// The single frame uses one DC_PRED block, no CDF adaptation, qindex 60,
// DCT_DCT 8x8 for Y and 4x4 for each chroma plane. All AC coefficients are 0.
module av1_dc_intra8 (
    input logic clk, rst,
    input logic pixel_valid,
    output logic pixel_ready,
    input logic [7:0] pixel,
    output logic byte_valid,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last,
    output logic [7:0] recon_y, recon_u, recon_v,
    output logic error
);
    typedef enum logic [4:0] {
        PIXELS, PARTITION, BLOCK_SKIP, Y_MODE, UV_MODE, TX_SKIP, TX_TYPE,
        EOB, BASE, RANGE, DC_SIGN, GOLOMB_ZERO, GOLOMB_DATA, ADVANCE,
        FINISH_TILE, WAIT_TILE, HEADER, TILE_PAYLOAD
    } state_t;
    state_t state;
    logic [6:0] sample_index;
    logic [14:0] plane_sum;
    logic [1:0] plane;
    logic signed [9:0] level [0:2];
    logic [8:0] magnitude, range_left, golomb_value;
    logic [3:0] golomb_zeros, golomb_bit;
    logic [4:0] header_index;
    logic ic_valid, ic_ready, tile_valid, tile_ready, tile_last;
    logic [7:0] tile_byte;
    logic [6:0] tile_length;  // 64-byte buffer covers this fixed syntax.
    logic [15:0] upper, lower, binary_split;
    logic [4:0] alphabet;
    logic [3:0] sym;
    logic [1:0] base_sym, range_sym;
    logic emit_one;

    function automatic logic signed [9:0] choose_level(
        input logic [14:0] sum, input logic chroma
    );
        integer avg, delta, scaled;
        avg = chroma ? (int'(sum)+8)/16 : (int'(sum)+32)/64;
        delta = avg-128;
        scaled = (delta<0 ? -delta : delta) * (chroma ? 32 : 64);
        scaled = (scaled+28)/57;
        return delta<0 ? -10'(scaled) : 10'(scaled);
    endfunction

    function automatic logic [7:0] inverse_dc(
        input logic signed [9:0] q, input logic chroma
    );
        integer value;
        value = (int'($signed(q))*57*2896 + 2048) >>> 12;
        if (!chroma) value = (value + 1) >>> 1;
        value = (value*2896+2048) >>> 12;
        value = 128 + ((value+8) >>> 4);
        return value<0 ? 8'd0 : value>255 ? 8'd255 : 8'(value);
    endfunction

    function automatic logic [3:0] high_bit(input logic [8:0] value);
        for (int k=8; k>0; k--) if (value[k]) return 4'(k);
        return 0;
    endfunction

    // Fixed uncompressed syntax is independent of all source pixels. The
    // seven-byte frame header and live tile length fit a one-byte LEB128.
    function automatic logic [7:0] header_byte(input logic [4:0] index,input logic [6:0] length);
        case (index)
            0: return 8'h12;  1: return 8'h00; // temporal delimiter
            2: return 8'h0a;  3: return 8'h09; // sequence header
            4,5,6: return 8'h00;
            7: return 8'h01;  8: return 8'h17;  9: return 8'he2;
            10: return 8'hd7; 11: return 8'hc0; 12: return 8'h02;
            13: return 8'h32; 14: return {1'b0,length}+8'd7; // OBU_FRAME
            15: return 8'h18; 16: return 8'h01; 17: return 8'h3c;
            18,19: return 8'h00;
            20: return 8'h04; default: return 8'h00;
        endcase
    endfunction

    assign pixel_ready = state==PIXELS;
    assign recon_y = inverse_dc(level[0],0);
    assign recon_u = inverse_dc(level[1],1);
    assign recon_v = inverse_dc(level[2],1);
    assign magnitude = 9'(level[plane][9] ? -level[plane] : level[plane]);
    assign base_sym = magnitude>=3 ? 2 : 2'(magnitude-9'd1);
    assign range_sym = range_left>=3 ? 3 : 2'(range_left);
    assign golomb_value = magnitude-9'd14;
    assign emit_one = state==GOLOMB_DATA && golomb_value[golomb_bit];
    assign byte_valid = state==HEADER || (state==TILE_PAYLOAD && tile_valid);
    assign byte_last = state==TILE_PAYLOAD && tile_last;
    assign byte_data = state==HEADER ? header_byte(header_index,tile_length) : tile_byte;
    assign tile_ready = state==TILE_PAYLOAD && byte_ready;

    // Inverse CDF endpoints from the public AV1 default CDFs. There are no
    // neighbors for this one block. The two chroma planes have the same tables.
    always_comb begin
        upper=32768; lower=0; alphabet=2; sym=0; binary_split=0; ic_valid=1;
        case (state)
            PARTITION: begin lower=13636; alphabet=4; end
            BLOCK_SKIP: lower=1097;
            Y_MODE: begin lower=17180; alphabet=13; end
            UV_MODE: begin lower=22361; alphabet=14; end
            TX_SKIP: begin binary_split=plane==0 ? 986 : 27273; sym=4'(magnitude==0); end
            TX_TYPE: begin upper=30898; lower=19026; sym=1; alphabet=7; end
            EOB: begin lower=plane==0 ? 31508 : 25131; alphabet=plane==0 ? 7 : 5; end
            BASE: begin
                sym=4'(base_sym); alphabet=3;
                case (base_sym)
                    0: lower=plane==0 ? 17529 : 6174;
                    1: begin upper=plane==0 ? 17529 : 6174; lower=plane==0 ? 2836 : 1556; end
                    default: upper=plane==0 ? 2836 : 1556;
                endcase
            end
            RANGE: begin
                sym=4'(range_sym); alphabet=4;
                case (range_sym)
                    0: lower=plane==0 ? 16769 : 17197;
                    1: begin upper=plane==0 ? 16769 : 17197; lower=plane==0 ? 10560 : 10536; end
                    2: begin upper=plane==0 ? 10560 : 10536; lower=plane==0 ? 7319 : 7019; end
                    3: upper=plane==0 ? 7319 : 7019;
                endcase
            end
            DC_SIGN: begin binary_split=plane==0 ? 16768 : 17536; sym=4'(level[plane][9]); end
            GOLOMB_ZERO, GOLOMB_DATA: begin binary_split=16384; sym=4'(emit_one); end
            FINISH_TILE: ;
            default: ic_valid=0;
        endcase
        if (binary_split!=0) begin
            upper = sym==0 ? 16'd32768 : binary_split;
            lower = sym==0 ? binary_split : 16'd0;
        end
    end
    av1_tile_range_writer #(.CAPACITY(64)) writer (
        .clk, .rst, .in_valid(ic_valid), .in_ready(ic_ready), .finish(state==FINISH_TILE),
        .icdf_before(upper), .icdf_after(lower), .symbol_index(sym), .alphabet_size(alphabet),
        .out_valid(tile_valid), .out_ready(tile_ready), .out_byte(tile_byte), .out_last(tile_last),
        .tile_length, .error
    );

    logic [8:0] range_offset;
    always_ff @(posedge clk) begin
        if (rst) begin
            state<=PIXELS; sample_index<=0; plane_sum<=0; plane<=0; header_index<=0;
            range_left<=0; range_offset<=0; golomb_zeros<=0; golomb_bit<=0;
            for (int i=0;i<3;i++) level[i]<=0;
        end else case (state)
            PIXELS: if (pixel_valid) begin
                if (sample_index==63 || sample_index==79 || sample_index==95) begin
                    level[plane]<=choose_level(plane_sum+15'(pixel),plane!=0);
                    plane_sum<=0;
                    if (sample_index==95) begin
                        plane<=0; state<=PARTITION; sample_index<=0;
                    end else begin plane<=plane+1'b1; sample_index<=sample_index+1'b1; end
                end else begin
                    plane_sum<=plane_sum+15'(pixel); sample_index<=sample_index+1'b1;
                end
            end
            PARTITION: if(ic_ready) state<=BLOCK_SKIP;
            BLOCK_SKIP: if(ic_ready) state<=Y_MODE;
            Y_MODE: if(ic_ready) state<=UV_MODE;
            UV_MODE: if(ic_ready) state<=TX_SKIP;
            TX_SKIP: if(ic_ready) state<=magnitude==0 ? ADVANCE : plane==0 ? TX_TYPE : EOB;
            TX_TYPE: if(ic_ready) state<=EOB;
            EOB: if(ic_ready) state<=BASE;
            BASE: if(ic_ready) begin
                range_left<=magnitude-9'd3; range_offset<=0; state<=magnitude>=3 ? RANGE : DC_SIGN;
            end
            RANGE: if(ic_ready) begin
                if(range_left<3 || range_offset==9) state<=DC_SIGN;
                else begin range_left<=range_left-3; range_offset<=range_offset+3; end
            end
            DC_SIGN: if(ic_ready) begin
                if(magnitude>=15) begin
                    golomb_zeros<=high_bit(golomb_value); golomb_bit<=high_bit(golomb_value);
                    state<=golomb_value==1 ? GOLOMB_DATA : GOLOMB_ZERO;
                end else state<=ADVANCE;
            end
            GOLOMB_ZERO: if(ic_ready) begin
                if(golomb_zeros==1) state<=GOLOMB_DATA;
                else golomb_zeros<=golomb_zeros-1'b1;
            end
            GOLOMB_DATA: if(ic_ready) begin
                if(golomb_bit==0) state<=ADVANCE;
                else golomb_bit<=golomb_bit-1'b1;
            end
            ADVANCE: begin
                if(plane==2) state<=FINISH_TILE;
                else begin plane<=plane+1'b1; state<=TX_SKIP; end
            end
            FINISH_TILE: if(ic_ready) state<=WAIT_TILE;
            WAIT_TILE: if(tile_valid) begin state<=HEADER; header_index<=0; end
            HEADER: if(byte_ready) begin
                if(header_index==21) state<=TILE_PAYLOAD;
                else header_index<=header_index+1'b1;
            end
            TILE_PAYLOAD: if(tile_valid && byte_ready && tile_last) begin state<=PIXELS; plane<=0; end
            default: state<=PIXELS;
        endcase
    end
endmodule
