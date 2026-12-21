// Four ordered DDR read clients, four credits per client, one 32-byte beat per read.
module avc_uhd_packed_reference_arbiter4 #(
    parameter int ADDRESS_BITS = 32,
    parameter int HANDLE_BITS = 16
) (
    input  logic clk, reset,
    input  logic picture_start_valid,
    output logic picture_start_ready,
    input  logic [3:0] picture_slice_mask,
    input  logic [3:0] slice_done,
    output logic picture_complete_valid,
    input  logic picture_complete_ready,
    output logic fault,
    output logic [4:0] outstanding_reads,

    input  logic [3:0] client_read_valid,
    output logic [3:0] client_read_ready,
    input  logic [3:0][ADDRESS_BITS-1:0] client_read_address,
    input  logic [3:0][HANDLE_BITS-1:0] client_read_handle,
    output logic [3:0] client_response_valid,
    input  logic [3:0] client_response_ready,
    output logic [255:0] client_response_data,
    output logic [3:0] client_response_error,

    output logic ddr_read_valid,
    input  logic ddr_read_ready,
    output logic [ADDRESS_BITS-1:0] ddr_read_address,
    output logic [HANDLE_BITS-1:0] ddr_read_handle,
    input  logic ddr_response_valid,
    output logic ddr_response_ready,
    input  logic [255:0] ddr_response_data,
    input  logic ddr_response_error
);
    logic [1:0] tags [0:15];
    logic [3:0] read_pointer, write_pointer;
    logic [2:0] lane_credits [0:3];
    logic [1:0] next_grant, held_lane, grant_lane, return_lane;
    logic [3:0] assigned_slices, finished_slices;
    logic active, held_valid, grant_valid, may_grant, issue, retire, bad_response, drained_after_edge;

    assign return_lane = tags[read_pointer];
    assign issue = ddr_read_valid && ddr_read_ready;
    assign retire = !reset && ddr_response_valid && ddr_response_ready && outstanding_reads != 0;
    // With no pending tag, consume the stray beat and latch the fault.
    assign ddr_response_ready = !reset && (outstanding_reads == 0 || client_response_ready[return_lane]);
    assign bad_response = !reset && ddr_response_valid && (outstanding_reads == 0 || ddr_response_error);
    assign client_response_data = ddr_response_data;
    assign picture_start_ready = !reset && !fault && !bad_response && !active;
    assign drained_after_edge = !issue && (outstanding_reads == 0 || (outstanding_reads == 1 && retire));
    assign may_grant = !reset && active && !picture_complete_valid && !fault && !bad_response &&
                       (outstanding_reads < 16 || retire);

    always_comb begin
        client_response_valid = '0;
        client_response_error = '0;
        if (!reset && ddr_response_valid && outstanding_reads != 0) begin
            client_response_valid[return_lane] = 1'b1;
            client_response_error[return_lane] = ddr_response_error;
        end
    end

    always_comb begin
        grant_valid = !reset && held_valid;
        grant_lane = held_valid ? held_lane : next_grant;
        for (int offset = 0; offset < 4; offset++) begin
            logic [1:0] lane;
            lane = next_grant + 2'(offset);
            if (!grant_valid && may_grant && assigned_slices[lane] && !finished_slices[lane] && client_read_valid[lane] &&
                (lane_credits[lane] < 4 || (retire && return_lane == lane))) begin
                grant_valid = 1'b1;
                grant_lane = lane;
            end
        end

        ddr_read_valid = grant_valid;
        ddr_read_address = client_read_address[grant_lane];
        ddr_read_handle = client_read_handle[grant_lane];
        client_read_ready = '0;
        if (grant_valid) client_read_ready[grant_lane] = ddr_read_ready;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            outstanding_reads <= '0;
            read_pointer <= '0;
            write_pointer <= '0;
            lane_credits <= '{default: '0};
            next_grant <= '0;
            assigned_slices <= '0;
            finished_slices <= '0;
            active <= 1'b0;
            held_valid <= 1'b0;
            held_lane <= '0;
            picture_complete_valid <= 1'b0;
            fault <= 1'b0;
        end else begin
            if (bad_response) fault <= 1'b1;

            if (issue) begin
                tags[write_pointer] <= grant_lane;
                write_pointer <= write_pointer + 1'b1;
                next_grant <= grant_lane + 1'b1;
            end
            if (retire) read_pointer <= read_pointer + 1'b1;
            case ({issue, retire})
                2'b10: outstanding_reads <= outstanding_reads + 1'b1;
                2'b01: outstanding_reads <= outstanding_reads - 1'b1;
                default: ;
            endcase

            for (int lane = 0; lane < 4; lane++) begin
                case ({issue && grant_lane == 2'(lane), retire && return_lane == 2'(lane)})
                    2'b10: lane_credits[lane] <= lane_credits[lane] + 1'b1;
                    2'b01: lane_credits[lane] <= lane_credits[lane] - 1'b1;
                    default: ;
                endcase
            end

            // Once offered to DDR, retain the grant until the handshake.
            held_valid <= grant_valid && !ddr_read_ready;
            if (grant_valid && !ddr_read_ready) held_lane <= grant_lane;

            if (picture_start_valid && picture_start_ready) begin
                active <= 1'b1;
                assigned_slices <= picture_slice_mask;
                finished_slices <= '0;
            end else if (active) begin
                finished_slices <= finished_slices | slice_done;
                if (picture_complete_valid && picture_complete_ready) begin
                    picture_complete_valid <= 1'b0;
                    active <= 1'b0;
                end else if (!picture_complete_valid && !fault && !bad_response &&
                             ((finished_slices | slice_done) & assigned_slices) == assigned_slices &&
                             drained_after_edge && !(grant_valid && !ddr_read_ready)) begin
                    picture_complete_valid <= 1'b1;
                end
            end
        end
    end
endmodule
