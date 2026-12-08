module hawkeye_dma_bank_mux (
    input logic clk, reset_n, bridge_idle,
    input hawkeye_mem_pkg::mem_request_t base_request, upload_request, download_request,
    output hawkeye_mem_pkg::mem_response_t base_response, upload_response, download_response,
    output logic base_bridge_idle,
    output hawkeye_mem_pkg::mem_request_t bridge_request,
    input hawkeye_mem_pkg::mem_response_t bridge_response
);
    import hawkeye_mem_pkg::*;
    typedef enum logic [1:0] {BASE, UPLOAD, DOWNLOAD} owner_t;
    owner_t owner;
    wire base_active = base_request.awvalid || base_request.wvalid || base_request.arvalid;
    wire upload_active = upload_request.awvalid || upload_request.wvalid;
    wire download_active = download_request.arvalid;
    assign base_bridge_idle = bridge_idle && owner == BASE && !upload_active && !download_active;

    always_comb begin
        base_response = '0;
        upload_response = '0;
        download_response = '0;
        case (owner)
            BASE: begin
                bridge_request = base_request;
                base_response = bridge_response;
            end
            UPLOAD: begin
                bridge_request = upload_request;
                upload_response = bridge_response;
            end
            DOWNLOAD: begin
                bridge_request = download_request;
                download_response = bridge_response;
            end
            default: bridge_request = '0;
        endcase
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) owner <= BASE;
        else begin
            case (owner)
                BASE: if (bridge_idle && !base_active) begin
                    if (upload_active) owner <= UPLOAD;
                    else if (download_active) owner <= DOWNLOAD;
                end
                UPLOAD: if (bridge_idle && !upload_active) owner <= BASE;
                DOWNLOAD: if (bridge_idle && !download_active) owner <= BASE;
                default: owner <= BASE;
            endcase
        end
    end
endmodule
