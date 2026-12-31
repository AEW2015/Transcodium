module p4v2_gts_share (
    input logic clk, reset,
    input logic credit_valid,
    input logic [18:0] credit_data,
    input logic upload_tx_valid, upload_tx_last, output logic upload_tx_ready,
    input logic [127:0] upload_tx_data, input logic [15:0] upload_tx_keep,
    input logic output_tx_valid, output_tx_last, output logic output_tx_ready,
    input logic [127:0] output_tx_data, input logic [15:0] output_tx_keep,
    output logic tx_valid, tx_last, input logic tx_ready,
    output logic [127:0] tx_data, output logic [15:0] tx_keep,
    output logic take_posted, take_nonposted,
    input logic rx_valid, rx_last, output logic rx_ready,
    input logic [127:0] rx_data,
    output logic upload_rx_valid, input logic upload_rx_ready,
    output logic output_rx_valid, input logic output_rx_ready,
    output logic unexpected_completion,
    output logic waiting_read_credit, waiting_write_credit,
    output logic idle
);
    logic tx_locked, tx_is_output, tx_first_pending, prefer_output;
    logic read_ok, write_ok;
    wire upload_eligible=upload_tx_valid && read_ok;
    wire output_eligible=output_tx_valid && (output_tx_data[30] ? write_ok : read_ok);
    assign waiting_read_credit=!reset && !tx_locked && !read_ok &&
                               (upload_tx_valid || (output_tx_valid && !output_tx_data[30]));
    assign waiting_write_credit=!reset && !tx_locked && !write_ok && output_tx_valid && output_tx_data[30];
    wire select_output=tx_locked ? tx_is_output : output_eligible && (!upload_eligible || prefer_output);
    assign tx_valid=!reset && (tx_locked ? (select_output ? output_tx_valid : upload_tx_valid) :
                                            (upload_eligible || output_eligible));
    assign {tx_last,tx_data,tx_keep}=select_output ? {output_tx_last,output_tx_data,output_tx_keep} :
                                                   {upload_tx_last,upload_tx_data,upload_tx_keep};
    wire tx_taken=tx_valid && tx_ready;
    wire first_taken=tx_taken && (!tx_locked || tx_first_pending);
    assign {take_posted,take_nonposted}={first_taken && tx_data[30],first_taken && !tx_data[30]};
    assign upload_tx_ready=tx_taken && !select_output;
    assign output_tx_ready=tx_taken && select_output;

    always_ff @(posedge clk) begin
        if (reset) begin
            tx_locked<=0;
            tx_first_pending<=0;
            prefer_output<=0;
        end else if (tx_valid) begin
            if (tx_taken && tx_last) begin
                tx_locked<=0;
                tx_first_pending<=0;
                prefer_output<=!select_output;
            end else begin
                tx_locked<=1;
                tx_is_output<=select_output;
                tx_first_pending<=(!tx_locked || tx_first_pending) && !tx_taken;
            end
        end
    end

    // Private requester interfaces can prepare work. Only this physical
    // packet owner consumes the endpoint's advertised shared credits.
    p4v2_gts_tx_credits shared_credit (
        .clk,.rst(reset),.update_valid(credit_valid),.update_data(credit_data),
        .take(first_taken),.kind(take_posted ? 2'd0 : 2'd1),.data_units(take_posted ? 7'd1 : 7'd0),
        .write_ok,.read_ok,.completion_ok(),.write_units(7'd1)
    );

    typedef enum logic [1:0] {HEADER, UPLOAD, OUTPUT, DROP} rx_route_t;
    rx_route_t rx_locked_route, rx_route;
    wire is_completion=rx_data[28:24]==5'b01010;
    wire [7:0] tag=rx_data[79:72];
    always_comb begin
        rx_route=rx_locked_route;
        if (rx_locked_route==HEADER) begin
            if (is_completion && tag<4) rx_route=UPLOAD;
            else if (is_completion && tag==8) rx_route=OUTPUT;
            else rx_route=DROP;
        end
    end
    assign upload_rx_valid=!reset && rx_valid && rx_route==UPLOAD;
    assign output_rx_valid=!reset && rx_valid && rx_route==OUTPUT;
    assign rx_ready=!reset && (rx_route==DROP ||
                              (rx_route==UPLOAD && upload_rx_ready) || (rx_route==OUTPUT && output_rx_ready));
    assign unexpected_completion=!reset && rx_valid && rx_ready && rx_locked_route==HEADER && rx_route==DROP;
    always_ff @(posedge clk) begin
        if (reset) rx_locked_route<=HEADER;
        else if (rx_valid && rx_ready) rx_locked_route<=rx_last ? HEADER : rx_route;
    end
    assign idle=!tx_locked && rx_locked_route==HEADER && !upload_tx_valid && !output_tx_valid;
endmodule
