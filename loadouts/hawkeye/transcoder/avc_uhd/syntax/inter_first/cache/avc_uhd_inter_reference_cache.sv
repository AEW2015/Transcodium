// Per-macroblock cache for scalar reads from one reference surface. A 32x32
// luma and two 16x16 chroma windows retain all samples in a 16x16 predictor's
// six-tap luma and bilinear chroma footprint, including picture-edge clamps.
module avc_uhd_inter_reference_cache #(
    parameter int REFERENCE_BITS = 16
) (
    input  logic clk, reset,
    input  logic start_valid,
    output logic start_ready,
    input  logic [REFERENCE_BITS-1:0] start_handle,
    input  logic start_cache_luma, start_cache_chroma,

    input  logic request_valid,
    output logic request_ready,
    input  logic [REFERENCE_BITS-1:0] request_handle,
    input  logic [1:0] request_plane,
    input  logic [11:0] request_x, request_y,
    output logic response_valid,
    input  logic response_ready,
    output logic [7:0] response_pixel,
    output logic response_error,
    output logic hit_commit,

    output logic fetch_valid,
    input  logic fetch_ready,
    output logic [REFERENCE_BITS-1:0] fetch_handle,
    output logic [1:0] fetch_plane,
    output logic [11:0] fetch_x, fetch_y,
    input  logic fetch_response_valid,
    output logic fetch_response_ready,
    input  logic [7:0] fetch_response_pixel,
    input  logic fetch_response_error
);
    typedef enum logic [1:0] {IDLE, LOOKUP, FILL, BYPASS} phase_t;
    phase_t phase;
    typedef logic [10:0] slot_t;
    typedef logic [15:0] tag_t;
    typedef struct packed {
        tag_t tag;
        logic [7:0] pixel;
    } entry_t;
    localparam int SLOTS = 32*32 + 2*16*16;

    entry_t entries [SLOTS];
    logic [SLOTS-1:0] valid;
    entry_t read_entry;
    slot_t request_slot, saved_slot;
    tag_t request_tag, saved_tag;
    logic [REFERENCE_BITS-1:0] owner_handle, saved_handle;
    logic [1:0] saved_plane;
    logic [11:0] saved_x, saved_y;
    logic cache_luma, cache_chroma, cache_request, may_hit, hit, fill, direct_request, external_response;

    assign start_ready = !reset && phase == IDLE;
    assign request_ready = !reset && !start_valid && phase == IDLE && (may_hit || fetch_ready);
    assign cache_request = request_handle == owner_handle &&
                           (request_plane == 0 ? cache_luma : request_plane != 3 && cache_chroma);
    assign may_hit = cache_request && valid[request_slot];
    assign direct_request = !reset && !start_valid && phase == IDLE && !may_hit;
    assign request_slot = request_plane == 0 ? {1'b0, request_y[4:0], request_x[4:0]} :
                          {2'b10, request_plane[1], request_y[3:0], request_x[3:0]};
    assign request_tag = request_plane == 0 ? {2'b0, request_y[11:5], request_x[11:5]} :
                         {request_y[11:4], request_x[11:4]};
    assign hit = phase == LOOKUP && read_entry.tag == saved_tag;
    assign fill = phase == LOOKUP && !hit;
    assign external_response = phase == FILL || phase == BYPASS;

    assign fetch_valid = direct_request ? request_valid : !reset && fill;
    assign fetch_handle = direct_request ? request_handle : saved_handle;
    assign fetch_plane = direct_request ? request_plane : saved_plane;
    assign fetch_x = direct_request ? request_x : saved_x;
    assign fetch_y = direct_request ? request_y : saved_y;
    assign fetch_response_ready = !reset && external_response && response_ready;
    assign response_valid = !reset && (hit || (external_response && fetch_response_valid));
    assign response_pixel = hit ? read_entry.pixel : fetch_response_pixel;
    assign response_error = external_response && fetch_response_error;
    assign hit_commit = !reset && hit && response_ready;

    // An empty slot forwards the fetch immediately. Populated slots use the
    // registered RAM read to check the tag. Only the validity bits need reset.
    always_ff @(posedge clk) begin
        if (request_valid && request_ready && may_hit)
            read_entry <= entries[request_slot];
        if (phase == FILL && fetch_response_valid && fetch_response_ready && !fetch_response_error)
            entries[saved_slot] <= {saved_tag, fetch_response_pixel};
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
            valid <= '0;
            {cache_luma, cache_chroma} <= '0;
        end else case (phase)
            IDLE: if (start_valid) begin
                owner_handle <= start_handle;
                {cache_luma, cache_chroma} <= {start_cache_luma, start_cache_chroma};
                valid <= '0;
            end else if (request_valid && request_ready) begin
                if (cache_request) begin
                    {saved_handle, saved_plane, saved_x, saved_y} <= {request_handle, request_plane, request_x, request_y};
                    {saved_slot, saved_tag} <= {request_slot, request_tag};
                    phase <= may_hit ? LOOKUP : FILL;
                end else begin
                    phase <= BYPASS;
                end
            end
            LOOKUP: begin
                if (hit_commit) phase <= IDLE;
                else if (fetch_valid && fetch_ready) phase <= FILL;
            end
            FILL, BYPASS: if (fetch_response_valid && fetch_response_ready) begin
                if (phase == FILL && !fetch_response_error) valid[saved_slot] <= 1;
                phase <= IDLE;
            end
            default: phase <= IDLE;
        endcase
    end
endmodule
