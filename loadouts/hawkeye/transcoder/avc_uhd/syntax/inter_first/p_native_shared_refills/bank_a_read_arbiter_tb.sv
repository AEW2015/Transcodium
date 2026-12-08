module bank_a_read_arbiter_tb;
    localparam int CLIENTS = 3;
    localparam int REQUESTS = 6;
    logic clk, reset;
    logic [CLIENTS-1:0] client_arvalid, client_arready, client_rvalid, client_rready;
    logic [CLIENTS-1:0][32:0] client_araddr;
    logic [CLIENTS-1:0][7:0] client_arlen;
    logic [255:0] client_rdata, rdata;
    logic [6:0] client_rid, arid, rid;
    logic [1:0] client_rresp, rresp, arburst;
    logic client_rlast, rlast, rvalid, rready, arvalid, arready, unexpected_rid;
    logic [32:0] araddr;
    logic [7:0] arlen;
    logic [2:0] arsize;

    avc_bank_a_read_arbiter #(.CLIENTS(CLIENTS), .READ_CREDITS(4)) dut (.*);

    function automatic logic [32:0] address(input int port, request);
        return 33'(1_048_576 + port * 65_536 + request * 256);
    endfunction

    function automatic logic [7:0] length(input int port, request);
        return (port == 2 && request % 2 == 1) ? 8'd7 : (port == 1 && request == 2) ? 8'd1 : 8'd0;
    endfunction

    function automatic logic [255:0] response_data(input int port, request, beat);
        int unsigned value;
        value = 1 + 1000 * port + 16 * request + beat;
        return 256'(value);
    endfunction

    function automatic logic [1:0] response_error(input int port, request, beat);
        return (port == 1 && request == 2 && beat == 1) ? 2'b10 : 2'b00;
    endfunction

    task automatic require(input bit pass, input string message);
        if (!pass) $fatal(1, "%s", message);
    endtask

    task automatic tick;
        clk = 1;
        #1;
        clk = 0;
        #1;
    endtask

    initial begin : exercise
        int submitted[CLIENTS], sent[CLIENTS], completed[CLIENTS], beat[CLIENTS];
        int issued, retired, responses, interleaved, error_count, peak, cycle, rr, owner, previous_owner;
        int stalls, response_stalls, rejected;
        bit response_pending, stalled_command;
        logic [47:0] held_command;

        clk = 0;
        reset = 1;
        client_arvalid = '0;
        client_araddr = '0;
        client_arlen = '0;
        client_rready = '0;
        arready = 0;
        rvalid = 0;
        rlast = 0;
        rid = '0;
        rresp = '0;
        rdata = '0;
        #1;
        tick();
        reset = 0;
        previous_owner = -1;
        while (retired < CLIENTS * REQUESTS) begin
            require(cycle < 500, "AXI arbiter replay timeout");
            for (int i = 0; i < CLIENTS; ++i) begin
                client_arvalid[i] = submitted[i] < REQUESTS;
                client_araddr[i] = address(i, submitted[i]);
                client_arlen[i] = length(i, submitted[i]);
                client_rready[i] = (cycle + i) % 7 < 4;
            end
            arready = cycle % 6 > 1;
            if (!response_pending && cycle >= 30 && cycle % 5 != 1) begin
                for (int position = 0; position < CLIENTS; ++position) begin
                    int selected;
                    selected = (rr + position) % CLIENTS;
                    if (!response_pending && sent[selected] > completed[selected]) begin
                        response_pending = 1;
                        owner = selected;
                    end
                end
            end
            rvalid = response_pending;
            rid = 7'(owner);
            rdata = response_data(owner, completed[owner], beat[owner]);
            rresp = response_error(owner, completed[owner], beat[owner]);
            rlast = beat[owner] == int'(length(owner, completed[owner]));
            #1;
            require(arsize == 3'd5 && arburst == 2'd1 && !unexpected_rid, "read command attributes or legal response status differs");
            if (stalled_command)
                require(arvalid && {arid, araddr, arlen} == held_command, "AXI AR changed under backpressure");
            stalled_command = arvalid && !arready;
            if (stalled_command) begin
                held_command = {arid, araddr, arlen};
                ++stalls;
            end
            if (arvalid && arready) begin
                int target;
                target = int'(arid);
                require(target < CLIENTS && araddr == address(target, sent[target]) && arlen == length(target, sent[target]),
                        "AXI owner ID, aligned address, length or ordering changed");
                if (issued < CLIENTS) require(target == issued, "initial AR fairness differs from round robin");
                ++sent[target];
                ++issued;
            end
            for (int i = 0; i < CLIENTS; ++i) begin
                require(!client_arready[i] || client_arvalid[i], "idle client received request admission");
                if (client_arready[i]) ++submitted[i];
                require(submitted[i] - completed[i] <= 4, "AR skid exceeded its reserved client credits");
                if (submitted[i] - completed[i] > peak) peak = submitted[i] - completed[i];
            end
            if (rvalid) begin
                require(client_rvalid == (3'b001 << owner) && client_rdata == rdata && client_rlast == rlast &&
                        client_rid == 0 && client_rresp == rresp && rready == client_rready[owner],
                        "AXI R response routed to the wrong local ID or ignored client stalls");
                if (rready) begin
                    if (previous_owner >= 0 && previous_owner != owner && beat[previous_owner] != 0) ++interleaved;
                    previous_owner = owner;
                    if (rresp != 0) ++error_count;
                    if (rlast) begin
                        ++retired;
                        ++completed[owner];
                        beat[owner] = 0;
                    end else begin
                        ++beat[owner];
                    end
                    rr = (owner + 1) % CLIENTS;
                    response_pending = 0;
                    ++responses;
                end else begin
                    ++response_stalls;
                end
            end else begin
                require(client_rvalid == 0, "response appeared without Bank A valid");
            end
            tick();
            ++cycle;
        end
        client_arvalid = '0;
        for (int fault = 0; fault < 2; ++fault) begin
            rvalid = 1;
            rid = fault == 0 ? 7'd127 : 7'd0;
            rlast = 1;
            #1;
            require(client_rvalid == 0 && rready, "unsolicited ID was routed to a decoder");
            ++rejected;
            tick();
            require(unexpected_rid, "unsolicited ID did not raise sticky routing status");
        end
        require(issued == 18 && responses == 40 && peak == 4 && stalls > 0 && response_stalls > 0 &&
                interleaved > 0 && error_count == 1 && rejected == 2, "missing directed AXI proof coverage");
        $display("AXI_READ_ARB_PASS %0d %0d %0d %0d %0d %0d %0d %0d", issued, responses, peak, stalls,
                 response_stalls, interleaved, error_count, rejected);
        $finish;
    end
endmodule
