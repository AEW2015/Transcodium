// Fixed-scratch host-to-DDR upload. Each 128-byte read owns its selected
// tag until the entire completion has drained. Account for DDR write
// retirement separately from PCIe receipt before handing off the surface.
module p4v2_gts_aligned_h2d (
    input  logic clk, rst, permitted,
    input  logic [15:0] requester_id,
    input  logic credit_valid,
    input  logic [18:0] credit_data,

    input  logic command_valid,
    output logic command_ready,
    input  logic [63:0] command_host_address,
    input  logic [31:0] command_host_capacity,
    input  logic [23:0] command_ddr_offset,
    input  logic [24:0] command_bytes,
    output logic done_valid, done_error, quarantined,
    input  logic done_ready,

    output logic tx_valid, tx_last,
    input  logic tx_ready,
    output logic [127:0] tx_data,
    output logic [15:0] tx_keep,
    input  logic rx_valid, rx_last,
    output logic rx_ready,
    input  logic [127:0] rx_data,
    input  logic [15:0] rx_keep,

    output logic store_valid,
    input  logic store_ready,
    output logic [32:0] store_address,
    output logic [255:0] store_data,
    input  logic store_retired, store_error
);
    localparam logic [32:0] DDR_BASE=33'h102000000;
    localparam logic [24:0] DDR_BYTES=25'h1000000;
    typedef enum logic [1:0] {TX_IDLE, TX_HEADER, TX_METADATA} tx_state_t;
    typedef enum logic [1:0] {RX_HEADER, RX_METADATA, RX_PAYLOAD, RX_DISCARD} rx_state_t;
    typedef enum logic [1:0] {NO_DESCRIPTOR, CHECK_DESCRIPTOR, ACTIVATE_DESCRIPTOR} descriptor_state_t;
    tx_state_t tx_state;
    rx_state_t rx_state;
    descriptor_state_t descriptor_state;

    logic active, read_credit;
    logic [17:0] groups_to_issue;
    logic [19:0] stores_to_receive, stores_to_retire;
    logic [63:0] next_host, tx_address;
    logic [32:0] next_ddr;
    logic [15:0] active_rid;
    logic [3:0] outstanding_tags;
    logic [25:0] tag_ddr_group[4];
    logic [3:0] tag_beats_done[4];
    logic [1:0] free_tag, tx_tag, rx_tag;
    logic [3:0] packet_beats, rx_group_progress;
    logic [25:0] rx_ddr_group;
    logic [127:0] completion_header, low_half;

    logic descriptor_aligned, descriptor_nonempty, descriptor_capacity_ok, descriptor_host_wrap;
    logic [24:0] descriptor_host_groups;
    logic [18:0] descriptor_ddr_end;
    // Only aligned 128-byte groups can reach TX. An aligned 25-bit length
    // can carry into bit 25 of the host address at most once.
    wire [18:0] host_group_end={1'b0,next_host[24:7]}+{1'b0,groups_to_issue};
    // The scratch base is aligned to DDR_BYTES, so its low bits hold the offset.
    wire [18:0] ddr_group_end=19'(next_ddr[23:7])+19'(groups_to_issue);
    wire validated=descriptor_aligned && descriptor_nonempty && descriptor_capacity_ok &&
                   !descriptor_host_wrap && descriptor_ddr_end<=19'(DDR_BYTES>>7);

    always_comb begin
        casez (outstanding_tags)
            4'b???0: free_tag=0;
            4'b??01: free_tag=1;
            4'b?011: free_tag=2;
            default: free_tag=3;
        endcase
    end

    assign command_ready=!rst && permitted && !active && !done_valid && !quarantined &&
                         descriptor_state==NO_DESCRIPTOR;
    assign tx_valid=!rst && tx_state!=TX_IDLE;
    assign tx_last=tx_state==TX_METADATA;
    assign tx_keep=16'hffff;
    wire tx_is_4dw=|tx_address[63:32];
    always_comb begin
        tx_data='0;
        if (tx_state==TX_HEADER) begin
            tx_data[31:24]=tx_is_4dw ? 8'h20 : 8'h00;
            tx_data[9:0]=10'd32;
            tx_data[63:32]={active_rid,6'd0,tx_tag,8'hff};
            tx_data[95:64]=tx_is_4dw ? tx_address[63:32] : tx_address[31:0];
            if (tx_is_4dw) tx_data[127:96]=tx_address[31:0];
        end
    end
    p4v2_gts_tx_credits credits (
        .clk,.rst,.update_valid(credit_valid),.update_data(credit_data),
        .take(tx_valid && tx_ready && tx_state==TX_HEADER),.kind(2'd1),.data_units(7'd0),
        .write_ok(),.read_ok(read_credit),.completion_ok(),.write_units(7'd0)
    );

    wire [1:0] header_tag=completion_header[73:72];
    wire [3:0] header_beats=completion_header[5:2];
    wire [3:0] remaining_beats=4'd8-tag_beats_done[header_tag];
    wire header_ok=completion_header[31:24]==8'h4a && completion_header[23:10]==0 &&
                   completion_header[9:6]==0 && completion_header[1:0]==0 &&
                   completion_header[47:44]==0 && completion_header[43:32]=={4'b0,remaining_beats,4'b0} &&
                   completion_header[95:80]==active_rid && completion_header[79:74]==0 &&
                   completion_header[71:64]=={1'b0,tag_beats_done[header_tag][2:0],4'b0} &&
                   outstanding_tags[header_tag] && (header_beats==4 || header_beats==8) &&
                   header_beats<=remaining_beats;
    wire metadata_ok=rx_keep==16'hffff && !rx_last && !rx_data[46] && rx_data[34:32]==0 && !rx_data[29];
    wire payload_ok=rx_keep==16'hffff && rx_last==(packet_beats==1);
    wire high_half=rx_group_progress[0];
    assign store_valid=!rst && active && !quarantined && !fault_now &&
                       rx_state==RX_PAYLOAD && rx_valid && payload_ok && high_half;
    // Metadata resolves the tag before any payload beat enters the writer.
    // Each aligned 128-byte group owns exactly four 32-byte DDR beats.
    assign store_address={rx_ddr_group,rx_group_progress[2:1],5'b0};
    assign store_data={rx_data,low_half};
    assign rx_ready=!rst && (quarantined || (active && (rx_state!=RX_PAYLOAD || !high_half || !payload_ok || store_ready)));
    wire take_rx=rx_valid && rx_ready && !quarantined;
    wire fault_now=active && (!permitted || store_error || (store_retired && stores_to_retire==0) ||
                   (take_rx && ((rx_state==RX_HEADER && (rx_keep!=16'hffff || rx_last)) ||
                               (rx_state==RX_METADATA && (!header_ok || !metadata_ok)) ||
                               (rx_state==RX_PAYLOAD && !payload_ok))));

    always_ff @(posedge clk) begin
        if (rst) begin
            active<=0;
            done_valid<=0;
            done_error<=0;
            quarantined<=0;
            tx_state<=TX_IDLE;
            rx_state<=RX_HEADER;
            descriptor_state<=NO_DESCRIPTOR;
            outstanding_tags<=0;
        end else begin
            if (done_valid && done_ready) done_valid<=0;
            case (descriptor_state)
                NO_DESCRIPTOR: if (command_valid && command_ready) begin
                    // Capture only. Descriptor arithmetic cannot control these enables.
                    active_rid<=requester_id;
                    next_host<=command_host_address;
                    next_ddr<=DDR_BASE+33'(command_ddr_offset);
                    groups_to_issue<=command_bytes[24:7];
                    stores_to_receive<=command_bytes[24:5];
                    stores_to_retire<=command_bytes[24:5];
                    descriptor_host_groups<=command_host_capacity[31:7];
                    descriptor_aligned<=!(|{command_host_address[6:0],command_ddr_offset[6:0],command_bytes[6:0]});
                    descriptor_state<=CHECK_DESCRIPTOR;
                end
                CHECK_DESCRIPTOR: begin
                    descriptor_nonempty<=next_host!=0 && groups_to_issue!=0;
                    descriptor_capacity_ok<=25'(groups_to_issue)<=descriptor_host_groups;
                    descriptor_host_wrap<=(&next_host[63:25]) && host_group_end[18];
                    descriptor_ddr_end<=ddr_group_end;
                    if (permitted) descriptor_state<=ACTIVATE_DESCRIPTOR;
                    else begin
                        descriptor_state<=NO_DESCRIPTOR;
                        done_valid<=1;
                        done_error<=1;
                    end
                end
                ACTIVATE_DESCRIPTOR: begin
                    descriptor_state<=NO_DESCRIPTOR;
                    if (permitted && validated) begin
                        active<=1;
                        done_error<=0;
                    end else begin
                        done_valid<=1;
                        done_error<=1;
                    end
                end
                default: descriptor_state<=NO_DESCRIPTOR;
            endcase

            case (tx_state)
                TX_IDLE: if (active && !quarantined && !fault_now && read_credit &&
                             groups_to_issue!=0 && outstanding_tags!=4'hf) begin
                    tx_tag<=free_tag;
                    tx_address<=next_host;
                    tag_ddr_group[free_tag]<=next_ddr[32:7];
                    tag_beats_done[free_tag]<=0;
                    tx_state<=TX_HEADER;
                end
                TX_HEADER: if (tx_ready) begin
                    outstanding_tags[tx_tag]<=1'b1;
                    groups_to_issue<=groups_to_issue-1'b1;
                    next_host<=next_host+64'd128;
                    next_ddr<=next_ddr+33'd128;
                    tx_state<=TX_METADATA;
                end
                TX_METADATA: if (tx_ready) tx_state<=TX_IDLE;
                default: tx_state<=TX_IDLE;
            endcase

            if (take_rx && !fault_now) begin
                case (rx_state)
                    RX_HEADER: begin
                        completion_header<=rx_data;
                        rx_state<=RX_METADATA;
                    end
                    RX_METADATA: begin
                        rx_tag<=header_tag;
                        rx_ddr_group<=tag_ddr_group[header_tag];
                        rx_group_progress<=tag_beats_done[header_tag];
                        packet_beats<=header_beats;
                        rx_state<=RX_PAYLOAD;
                    end
                    RX_PAYLOAD: begin
                        packet_beats<=packet_beats-1'b1;
                        rx_group_progress<=rx_group_progress+1'b1;
                        if (!high_half) low_half<=rx_data;
                        else stores_to_receive<=stores_to_receive-1'b1;
                        if (rx_last) begin
                            tag_beats_done[rx_tag]<=rx_group_progress+1'b1;
                            if (rx_group_progress==7) outstanding_tags[rx_tag]<=1'b0;
                            rx_state<=RX_HEADER;
                        end
                    end
                    default: rx_state<=RX_DISCARD;
                endcase
            end

            if (active && !quarantined && store_retired && stores_to_retire!=0)
                stores_to_retire<=stores_to_retire-1'b1;
            if (fault_now) begin
                active<=0;
                done_valid<=1;
                done_error<=1;
                quarantined<=1;
                rx_state<=RX_DISCARD;
            end else if (active && tx_state==TX_IDLE && outstanding_tags==0 && groups_to_issue==0 &&
                         stores_to_receive==0 && stores_to_retire==0) begin
                active<=0;
                done_valid<=1;
            end
        end
    end
endmodule
