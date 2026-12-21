// Two short-term progressive references, one active entry per list.
// Only a fenced, successful decode can change the live reference set.
module avc_uhd_reference_pictures #(
    parameter int TAG_BITS = 32,
    parameter int SURFACE_BITS = 32,
    parameter int FRAME_NUM_BITS = 4
) (
    input  logic                        clk, reset,
    input  logic                        in_valid,
    output logic                        in_ready,
    input  logic [TAG_BITS-1:0]         in_tag,
    input  logic [SURFACE_BITS-1:0]     in_surface,
    input  logic [FRAME_NUM_BITS-1:0]   in_frame_num,
    input  logic signed [31:0]         in_poc,
    input  logic [1:0]                  in_slice,
    input  logic                        in_reference, in_idr, in_profile_ok,

    output logic                        plan_valid,
    input  logic                        plan_ready,
    output logic [TAG_BITS-1:0]         plan_tag,
    output logic                        plan_error,
    output logic [1:0]                  plan_list_valid,
    output logic [SURFACE_BITS-1:0]     plan_l0_surface, plan_l1_surface,
    output logic signed [31:0]         plan_l0_poc, plan_l1_poc,

    input  logic                        done_valid,
    output logic                        done_ready,
    input  logic [TAG_BITS-1:0]         done_tag,
    input  logic                        done_success, done_fenced,

    output logic                        report_valid,
    input  logic                        report_ready,
    output logic [TAG_BITS-1:0]         report_tag,
    output logic [1:0]                  report_status,
    output logic [SURFACE_BITS-1:0]     report_surface,
    output logic                        report_published,
    output logic [1:0]                  report_retired_valid,
    output logic [SURFACE_BITS-1:0]     report_retired0, report_retired1
);
    localparam logic [1:0] P_SLICE = 0, B_SLICE = 1, I_SLICE = 2;
    localparam logic [1:0] DECODED = 0, DECODE_FAILED = 1, UNFENCED = 2, WRONG_TAG = 3;

    typedef enum logic [1:0] {IDLE, PLAN, DECODE, REPORT} state_t;
    typedef struct packed {
        logic [FRAME_NUM_BITS-1:0] frame_num;
        logic signed [31:0] poc;
        logic [SURFACE_BITS-1:0] surface;
    } picture_t;

    state_t state;
    picture_t dpb[2], current;
    logic [1:0] live;
    logic current_reference, current_idr, resume_decode;

    logic malformed, l0_index, l1_index, store_index;
    logic past0, past1;
    logic signed [FRAME_NUM_BITS:0] request_num0, request_num1, current_num0, current_num1;

    function automatic logic signed [FRAME_NUM_BITS:0] frame_num_wrap(
        input logic [FRAME_NUM_BITS-1:0] stored,
        input logic [FRAME_NUM_BITS-1:0] incoming
    );
        // Setting the sign bit subtracts MaxFrameNum from the stored value.
        return $signed({stored > incoming, stored});
    endfunction

    assign in_ready = !reset && state == IDLE;
    assign plan_valid = !reset && state == PLAN;
    assign done_ready = !reset && state == DECODE;
    assign report_valid = !reset && state == REPORT;

    assign request_num0 = frame_num_wrap(dpb[0].frame_num, in_frame_num);
    assign request_num1 = frame_num_wrap(dpb[1].frame_num, in_frame_num);
    assign current_num0 = frame_num_wrap(dpb[0].frame_num, current.frame_num);
    assign current_num1 = frame_num_wrap(dpb[1].frame_num, current.frame_num);

    assign past0 = $signed(dpb[0].poc) < in_poc;
    assign past1 = $signed(dpb[1].poc) < in_poc;

    always_comb begin
        malformed = !in_profile_ok || in_slice > I_SLICE;
        if (in_idr) begin
            malformed |= !in_reference || in_slice != I_SLICE || in_frame_num != 0 || in_poc != 0;
        end else begin
            malformed |= live == 0;
        end
        for (int index = 0; index < 2; index++) begin
            if (live[index]) begin
                malformed |= dpb[index].surface == in_surface;
                if (!in_idr) begin
                    // The progressive Sony stream has a unique POC per picture.
                    malformed |= dpb[index].poc == in_poc;
                    malformed |= in_reference && dpb[index].frame_num == in_frame_num;
                end
            end
        end
    end

    always_comb begin
        l0_index = !live[0];
        l1_index = l0_index;
        if (&live) begin
            if (in_slice == P_SLICE) begin
                l0_index = request_num1 > request_num0;
            end else if (in_slice == B_SLICE) begin
                if (past0 != past1) begin
                    // List 0 starts with a past picture, list 1 with a future picture.
                    l0_index = past1;
                end else if (past0) begin
                    l0_index = $signed(dpb[1].poc) > $signed(dpb[0].poc);
                end else begin
                    l0_index = $signed(dpb[1].poc) < $signed(dpb[0].poc);
                end
                // Same-side pictures initially give the two lists identical
                // order. With two entries the normative swap puts the other
                // reference first in list 1. Opposite sides also start apart.
                l1_index = !l0_index;
            end
        end
    end

    always_comb begin
        if (current_idr || !live[0])
            store_index = 0;
        else if (!live[1])
            store_index = 1;
        else
            store_index = current_num1 < current_num0;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            live <= 0;
        end else begin
            case (state)
                IDLE: if (in_valid) begin
                    state <= PLAN;
                    plan_tag <= in_tag;
                    plan_error <= malformed;
                    plan_list_valid <= 0;
                    plan_l0_surface <= 0;
                    plan_l1_surface <= 0;
                    plan_l0_poc <= 0;
                    plan_l1_poc <= 0;
                    if (!malformed) begin
                        current <= '{frame_num: in_frame_num, poc: in_poc, surface: in_surface};
                        current_reference <= in_reference;
                        current_idr <= in_idr;
                        if (in_slice != I_SLICE) begin
                            plan_list_valid[0] <= 1;
                            plan_l0_surface <= dpb[l0_index].surface;
                            plan_l0_poc <= dpb[l0_index].poc;
                        end
                        if (in_slice == B_SLICE) begin
                            plan_list_valid[1] <= 1;
                            plan_l1_surface <= dpb[l1_index].surface;
                            plan_l1_poc <= dpb[l1_index].poc;
                        end
                    end
                end
                PLAN: if (plan_ready) state <= plan_error ? IDLE : DECODE;
                DECODE: if (done_valid) begin
                    state <= REPORT;
                    report_tag <= done_tag;
                    report_surface <= done_tag == plan_tag ? current.surface : '0;
                    report_published <= 0;
                    report_retired_valid <= 0;
                    report_retired0 <= 0;
                    report_retired1 <= 0;
                    resume_decode <= done_tag != plan_tag || !done_fenced;
                    if (done_tag != plan_tag) begin
                        report_status <= WRONG_TAG;
                    end else if (!done_fenced) begin
                        report_status <= UNFENCED;
                    end else if (!done_success) begin
                        report_status <= DECODE_FAILED;
                    end else begin
                        report_status <= DECODED;
                        if (current_reference) begin
                            report_published <= 1;
                            dpb[store_index] <= current;
                            if (current_idr) begin
                                report_retired_valid <= live;
                                if (live[0]) report_retired0 <= dpb[0].surface;
                                if (live[1]) report_retired1 <= dpb[1].surface;
                                live <= 2'b01;
                            end else begin
                                if (live[store_index]) begin
                                    report_retired_valid[0] <= 1;
                                    report_retired0 <= dpb[store_index].surface;
                                end
                                live[store_index] <= 1;
                            end
                        end
                    end
                end
                REPORT: if (report_ready) state <= resume_decode ? DECODE : IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
