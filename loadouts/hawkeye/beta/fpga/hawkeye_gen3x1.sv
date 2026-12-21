// Arria 10 Gen3 x1, single-packet 64-bit Avalon-ST at 125 MHz.
// Both the wide application port and the physical TX use ready at n-2.
// RX never throttles the HIP. Carry alignment qwords verbatim.
module hawkeye_gen3x1 (
    input logic clk, up, master, id_valid, dma_permit, rid_pending,
    input logic [15:0] current_id,
    input logic rx64_valid, rx64_sop, rx64_eop, rx64_error,
    input logic [63:0] rx64_data,
    input logic [7:0] rx64_bar,
    output logic rx_valid, rx_sop, rx_eop, rx_error,
    output logic [7:0] rx_bar,
    output logic [255:0] rx_data,
    input logic tx_valid, tx_sop, tx_eop,
    input logic [1:0] tx_empty,
    input logic [255:0] tx_data,
    output logic tx_ready, tx_idle, posted_pending, fault,
    input logic tx64_ready,
    output logic tx64_valid, tx64_sop, tx64_eop,
    output logic [63:0] tx64_data
);
    logic [1:0] rx_at;
    logic [191:0] assembled;
    logic [7:0] packet_bar;
    logic first, errors, receiving;
    wire end_word = rx64_eop || rx_at == 3;
    always_ff @(posedge clk) begin
        if (!up) begin
            rx_at <= 0;
            receiving <= 0;
            rx_valid <= 0;
            errors <= 0;
        end else begin
            rx_valid <= rx64_valid && end_word;
            if (rx64_valid) begin
                if (rx64_sop) packet_bar <= rx64_bar;
                if (rx_at == 0) first <= rx64_sop;
                receiving <= !rx64_eop;
                rx_at <= end_word ? 2'd0 : rx_at + 1'b1;
                errors <= !end_word && (errors || rx64_error);
                if (end_word) begin
                    rx_bar <= rx64_sop ? rx64_bar : packet_bar;
                    rx_sop <= rx_at == 0 ? rx64_sop : first;
                    rx_eop <= rx64_eop;
                    rx_error <= errors || rx64_error;
                end
                case (rx_at)
                    0: begin
                        assembled[63:0] <= rx64_data;
                        if (rx64_eop) rx_data <= {192'b0,rx64_data};
                    end
                    1: begin
                        assembled[127:64] <= rx64_data;
                        if (rx64_eop) rx_data <= {128'b0,rx64_data,assembled[63:0]};
                    end
                    2: begin
                        assembled[191:128] <= rx64_data;
                        if (rx64_eop) rx_data <= {64'b0,rx64_data,assembled[127:0]};
                    end
                    3: rx_data <= {rx64_data,assembled};
                endcase
            end
        end
    end

    // A 256-byte payload and aligned header need at most nine entries.
    // A packet can start only when its EOP is buffered. A stall on the
    // wide port can never create a physical gap in the middle of a TLP.
    typedef struct packed {
        logic sop, eop;
        logic [1:0] last;
        logic [255:0] data;
    } beat_t;
    (* ramstyle = "logic" *) beat_t fifo[16];
    logic [3:0] head, tail;
    logic [4:0] used, packets, posted, waiting_dma;
    logic [1:0] part, credits;
    logic ingesting, ready_q, sending_post, out_post;
    beat_t front;
    assign front = fifo[head];
    wire is_post = front.data[31:24] == 8'h60;
    wire starts = front.sop && part == 0;
    wire final_part = part == front.last;
    wire ends = front.eop && final_part;
    wire sending = up && ready_q && packets != 0;
    wire dma_header = is_post || front.data[31:24] == 8'h20;
    wire invalid_owner = packets != 0 && starts && dma_header &&
                         front.data[63:48] != current_id;
    wire bad_tx = tx_valid && (!credits[1] || tx_sop == ingesting || used == 16);
    wire bad_rx = rx64_valid && (rx64_sop == receiving);
    wire push = up && !fault && tx_valid && !bad_tx;
    wire push_dma = push && tx_sop && (tx_data[31:24] == 8'h60 || tx_data[31:24] == 8'h20);
    // Ownership must survive the entire wait, even with ready held low.
    // A tentative RID sample pauses the SOP only. A confirmed revocation
    // poisons queued requests until link reset. Finish any TLP in progress.
    wire revoked = (waiting_dma != 0 || push_dma) && (!dma_permit || !master || !id_valid);
    wire block_start = fault || invalid_owner || revoked || bad_rx || bad_tx ||
                       (dma_header && rid_pending);
    wire issue = sending && (!starts || !block_start);
    wire start_dma = issue && starts && dma_header;
    wire retire = issue && final_part;
    wire push_post = push && tx_sop && tx_data[31:24] == 8'h60;
    wire pop_post = tx64_valid && tx64_eop && out_post;

    // Reserve space for the two grants already in flight plus this grant.
    assign tx_ready = up && !fault && used <= 13;
    assign posted_pending = posted != 0 || push_post;
    assign tx_idle = up && !fault && !tx_valid && used == 0 && !tx64_valid;
    always_ff @(posedge clk) begin
        if (!up) begin
            fault <= 0;
            head <= 0;
            tail <= 0;
            used <= 0;
            packets <= 0;
            part <= 0;
            ready_q <= 0;
            credits <= 0;
            ingesting <= 0;
            tx64_valid <= 0;
            tx64_sop <= 0;
            tx64_eop <= 0;
            posted <= 0;
            waiting_dma <= 0;
            sending_post <= 0;
            out_post <= 0;
        end else begin
            if (invalid_owner || revoked || bad_rx || bad_tx) fault <= 1;
            ready_q <= tx64_ready;
            credits <= {credits[0],tx_ready};
            if (push) begin
                fifo[tail] <= {tx_sop,tx_eop,tx_eop ? ~tx_empty : 2'd3,tx_data};
                tail <= tail + 1'b1;
                ingesting <= !tx_eop;
            end
            tx64_valid <= issue;
            tx64_sop <= issue && starts;
            tx64_eop <= issue && ends;
            if (issue) begin
                tx64_data <= front.data[64*part+:64];
                out_post <= starts ? is_post : sending_post;
                if (starts) sending_post <= is_post;
                part <= final_part ? 2'd0 : part + 1'b1;
                if (final_part) head <= head + 1'b1;
            end
            case ({push,retire})
                2'b10: used <= used + 1'b1;
                2'b01: used <= used - 1'b1;
                default: ;
            endcase
            case ({push && tx_eop,issue && ends})
                2'b10: packets <= packets + 1'b1;
                2'b01: packets <= packets - 1'b1;
                default: ;
            endcase
            case ({push_post,pop_post})
                2'b10: posted <= posted + 1'b1;
                2'b01: posted <= posted - 1'b1;
                default: ;
            endcase
            case ({push_dma,start_dma})
                2'b10: waiting_dma <= waiting_dma + 1'b1;
                2'b01: waiting_dma <= waiting_dma - 1'b1;
                default: ;
            endcase
        end
    end
`ifndef SYNTHESIS
    always @(posedge clk) if (up && !fault) begin
        assert (used <= 16 && packets <= used);
        assert (!pop_post || posted != 0);
        assert (waiting_dma <= used);
        assert (!start_dma || (waiting_dma != 0 && dma_permit && master && id_valid && !rid_pending));
        assert (!retire || used != 0);
    end
`endif
endmodule
