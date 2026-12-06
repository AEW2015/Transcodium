// Privileged BAR queue for the native DMA backend. A driver registers one
// coherent host allocation per session. Descriptors carry offsets only.
module gts_ddr_dma_csr #(
    parameter logic [32:0] DDR_BASE=33'h102000000,
    parameter logic [31:0] DDR_BYTES=32'h01000000,
    parameter bit REQUIRE_MODE=0
) (
    input logic clk, rst, permitted,
    input logic codec_idle, request_idle, dma_mode_active,
    input logic dma_descriptor_permit,
    output logic dma_mode_requested,
    input logic csr_write,
    input logic [4:0] csr_index,
    input logic [31:0] csr_wdata,
    output logic [31:0] csr_rdata,
    output logic [31:0] session_id,
    output logic aperture_registered,
    output logic cmd_valid, cmd_to_host, cmd_eos,
    input logic cmd_ready,
    output logic [31:0] cmd_session, cmd_sequence, cmd_length, host_capacity, ddr_capacity,
    output logic [63:0] cmd_pts, cmd_host_addr,
    output logic [32:0] cmd_ddr_addr,
    input logic done_valid, done_to_host, done_eos,
    output logic done_ready,
    input logic [2:0] done_status,
    input logic [31:0] done_session, done_sequence, done_length,
    input logic [63:0] done_pts
);
    localparam logic [31:0] MAGIC_REGISTER=32'h52454731, MAGIC_POP=32'h504f5031;
    localparam logic [31:0] MAX_HOST_BYTES=32'h02000000;
    logic registered, issued, result_ready, csr_error;
    logic [63:0] aperture_base;
    logic [31:0] aperture_size, host_offset, ddr_offset;
    logic [31:0] result_header, result_session, result_sequence, result_length;
    logic [63:0] result_pts;
    logic queue_idle, check_pending, submit_pending;
    logic [32:0] host_limit, ddr_limit;
    logic host_in_range, ddr_in_range, length_zero, offsets_zero;
    (* preserve, dont_retime *) logic [32:0] host_addr_low;
    logic [31:0] host_addr_high, host_addr_carried_high;
    wire [64:0] host_end={1'b0,aperture_base}+65'(aperture_size);
    wire registration_ok=session_id!=0 && aperture_base!=0 && aperture_base[5:0]==0 &&
                         aperture_size!=0 && aperture_size<=MAX_HOST_BYTES && !host_end[64];
    wire submit_permitted=registered && permitted && (!REQUIRE_MODE || dma_mode_active);
    wire descriptor_ok=dma_descriptor_permit && (cmd_eos ? length_zero && offsets_zero :
                                !length_zero && host_in_range && ddr_in_range);
    assign aperture_registered=registered;
    assign cmd_session=session_id;
    assign done_ready=issued && !result_ready;

    // The doorbell locks the descriptor and clocks its end addresses into
    // the first stage. The following clock checks the registered limits.
    always_ff @(posedge clk) begin
        host_limit<={1'b0,host_offset}+33'(cmd_length);
        ddr_limit<={1'b0,ddr_offset}+33'(cmd_length);
        // Offsets are held throughout admission. Form the descriptor address
        // and limits in parallel with the existing two-cycle doorbell check.
        host_addr_low<={1'b0,aperture_base[31:0]}+33'(host_offset);
        host_addr_high<=aperture_base[63:32];
        host_addr_carried_high<=aperture_base[63:32]+32'd1;
        cmd_host_addr<={host_addr_low[32] ? host_addr_carried_high : host_addr_high,host_addr_low[31:0]};
        cmd_ddr_addr<=DDR_BASE+33'(ddr_offset);
        host_capacity<=aperture_size-host_offset;
        ddr_capacity<=DDR_BYTES-ddr_offset;
        host_in_range<=host_limit<=33'(aperture_size);
        ddr_in_range<=ddr_limit<=33'(DDR_BYTES);
        length_zero<=cmd_length==0;
        offsets_zero<=host_offset==0 && ddr_offset==0;
    end

    always_comb begin
        case(csr_index)
            0: csr_rdata=32'h444d4131;
            1: csr_rdata={27'b0,permitted,csr_error,result_ready,registered,queue_idle};
            2: csr_rdata=aperture_base[31:0];
            3: csr_rdata=aperture_base[63:32];
            4: csr_rdata=aperture_size;
            5: csr_rdata=session_id;
            7: csr_rdata=host_offset;
            8: csr_rdata=ddr_offset;
            9: csr_rdata=cmd_length;
            10: csr_rdata=cmd_sequence;
            11: csr_rdata=cmd_pts[31:0];
            12: csr_rdata=cmd_pts[63:32];
            14: csr_rdata=result_ready ? result_header : 0;
            15: csr_rdata=result_ready ? result_session : 0;
            16: csr_rdata=result_ready ? result_sequence : 0;
            17: csr_rdata=result_ready ? result_length : 0;
            18: csr_rdata=result_ready ? result_pts[31:0] : 0;
            19: csr_rdata=result_ready ? result_pts[63:32] : 0;
            21: csr_rdata={30'b0,dma_mode_active,dma_mode_requested};
            default: csr_rdata=0;
        endcase
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            registered<=0; issued<=0; result_ready<=0; csr_error<=0; cmd_valid<=0;
            queue_idle<=1; check_pending<=0; submit_pending<=0;
            dma_mode_requested<=0;
            cmd_to_host<=0; cmd_eos<=0; session_id<=0; aperture_base<=0; aperture_size<=0;
            host_offset<=0; ddr_offset<=0; cmd_length<=0; cmd_sequence<=0; cmd_pts<=0;
        end else begin
            check_pending<=0;
            submit_pending<=check_pending && submit_permitted;
            if(check_pending && !submit_permitted) begin
                queue_idle<=1;
                csr_error<=1;
            end
            if(submit_pending) begin
                if(submit_permitted && descriptor_ok) cmd_valid<=1;
                else begin
                    queue_idle<=1;
                    csr_error<=1;
                end
            end
            if(cmd_valid && cmd_ready) begin
                cmd_valid<=0;
                issued<=1;
            end
            if(done_valid && done_ready) begin
                issued<=0; result_ready<=1;
                result_header<={27'b0,done_eos,done_to_host,done_status};
                result_session<=done_session; result_sequence<=done_sequence;
                result_length<=done_length; result_pts<=done_pts;
            end
            if(csr_write) begin
                case(csr_index)
                    2: if(!registered) aperture_base[31:0]<=csr_wdata;
                    3: if(!registered) aperture_base[63:32]<=csr_wdata;
                    4: if(!registered) aperture_size<=csr_wdata;
                    5: if(!registered) session_id<=csr_wdata;
                    6: if(!registered && registration_ok && csr_wdata==MAGIC_REGISTER)
                           registered<=1;
                       else csr_error<=1;
                    7: if(queue_idle) host_offset<=csr_wdata;
                    8: if(queue_idle) ddr_offset<=csr_wdata;
                    9: if(queue_idle) cmd_length<=csr_wdata;
                    10: if(queue_idle) cmd_sequence<=csr_wdata;
                    11: if(queue_idle) cmd_pts[31:0]<=csr_wdata;
                    12: if(queue_idle) cmd_pts[63:32]<=csr_wdata;
                    13: if(submit_permitted && queue_idle && csr_wdata[31:2]==0) begin
                            cmd_to_host<=csr_wdata[0];
                            cmd_eos<=csr_wdata[1];
                            queue_idle<=0;
                            check_pending<=1;
                        end else csr_error<=1;
                    20: if(result_ready && csr_wdata==MAGIC_POP) begin
                            result_ready<=0;
                            queue_idle<=1;
                        end
                        else csr_error<=1;
                    21: if(REQUIRE_MODE && queue_idle && request_idle && codec_idle &&
                           csr_wdata[31:1]==0) dma_mode_requested<=csr_wdata[0];
                        else csr_error<=1;
                    default: ;
                endcase
            end
        end
    end
endmodule
