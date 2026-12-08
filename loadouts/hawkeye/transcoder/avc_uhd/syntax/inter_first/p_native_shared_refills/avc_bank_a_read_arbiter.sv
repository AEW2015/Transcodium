// Fixed local ID 0 for the native reference adapters and I420 scale reader.
// Bank A uses one AXI ID per client so each client's bursts return in order.
module avc_bank_a_read_arbiter #(
    parameter int CLIENTS = 9,
    parameter int READ_CREDITS = 4
) (
    input logic clk, reset,
    input logic [CLIENTS-1:0] client_arvalid,
    output logic [CLIENTS-1:0] client_arready,
    input logic [CLIENTS-1:0][32:0] client_araddr,
    input logic [CLIENTS-1:0][7:0] client_arlen,
    output logic [CLIENTS-1:0] client_rvalid,
    input logic [CLIENTS-1:0] client_rready,
    output logic [255:0] client_rdata,
    output logic [6:0] client_rid,
    output logic [1:0] client_rresp,
    output logic client_rlast,

    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    output logic [2:0] arsize,
    output logic [1:0] arburst,
    input logic rvalid,
    output logic rready,
    input logic [255:0] rdata,
    input logic [6:0] rid,
    input logic [1:0] rresp,
    input logic rlast,
    output logic unexpected_rid
);
    localparam int SELECT_BITS = CLIENTS > 1 ? $clog2(CLIENTS) : 1;
    localparam int CREDIT_BITS = $clog2(READ_CREDITS + 1);
    typedef logic [SELECT_BITS-1:0] owner_t;
    typedef logic [CREDIT_BITS-1:0] count_t;

    owner_t first_owner, held_owner, selected, returning;
    count_t outstanding[CLIENTS];
    logic held_valid, found, issued, admitted, known_response, retired;

    initial begin
        if (CLIENTS < 1 || CLIENTS > 128 || READ_CREDITS < 1)
            $error("Bank A read arbiter needs 1–128 clients and positive credits");
    end

    always_comb begin
        found = 0;
        selected = '0;
        for (int offset = 0; offset < CLIENTS; ++offset) begin
            int candidate;
            candidate = int'(first_owner) + offset;
            if (candidate >= CLIENTS) candidate -= CLIENTS;
            if (!found && client_arvalid[candidate] &&
                int'(outstanding[candidate]) + int'(held_valid && held_owner == owner_t'(candidate)) < READ_CREDITS) begin
                found = 1;
                selected = owner_t'(candidate);
            end
        end
        client_arready = '0;
        if (!reset && found && (!held_valid || issued)) client_arready[selected] = 1;
    end

    assign admitted = |client_arready;
    assign issued = arvalid && arready;
    assign arvalid = !reset && held_valid;
    assign arid = 7'(held_owner);
    assign arsize = 3'd5;
    assign arburst = 2'd1;

    assign returning = owner_t'(rid);
    assign known_response = int'(rid) < CLIENTS && outstanding[returning] != 0;
    assign rready = !reset && (known_response ? client_rready[returning] : 1'b1);
    assign retired = rvalid && rready && rlast && known_response;
    assign {client_rdata, client_rresp, client_rlast} = {rdata, rresp, rlast};
    assign client_rid = '0;
    always_comb begin
        client_rvalid = '0;
        if (!reset && known_response && rvalid) client_rvalid[returning] = 1;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            held_valid <= 0;
            first_owner <= '0;
            unexpected_rid <= 0;
            for (int i = 0; i < CLIENTS; ++i) outstanding[i] <= '0;
        end else begin
            if (admitted) begin
                held_valid <= 1;
                held_owner <= selected;
                araddr <= client_araddr[selected];
                arlen <= client_arlen[selected];
                first_owner <= selected == owner_t'(CLIENTS - 1) ? '0 : selected + 1'b1;
            end else if (issued) begin
                held_valid <= 0;
            end
            if (rvalid && rready && !known_response) unexpected_rid <= 1;
            for (int i = 0; i < CLIENTS; ++i) begin
                case ({issued && held_owner == owner_t'(i), retired && returning == owner_t'(i)})
                    2'b10: outstanding[i] <= outstanding[i] + 1'b1;
                    2'b01: outstanding[i] <= outstanding[i] - 1'b1;
                    default: ;
                endcase
            end
        end
    end
endmodule
