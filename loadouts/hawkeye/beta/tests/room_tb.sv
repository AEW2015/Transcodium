module room_tb;
    import hawkeye_mem_pkg::*;
    bit clk;
    logic reset_n = 1;
    logic admit = 1;
    mem_request_t [1:0] req;
    mem_request_t memory_req;
    mem_response_t [1:0] rsp;
    mem_response_t memory_rsp;
    logic idle, fault;

    hawkeye_dma_bank_arbiter #(
        .WRITE_DEPTH(16), .REGISTER_BASE_READ_OUTPUT(1), .REGISTERED_WRITE_ROOM(1)
    ) dut (
        .clk, .reset_n, .admit,
        .base_request(req[0]), .upload_request(req[1]), .download_request('0),
        .base_response(rsp[0]), .upload_response(rsp[1]), .download_response(),
        .memory_request(memory_req), .memory_response(memory_rsp),
        .idle, .protocol_fault(fault), .base_read_empty()
    );

    typedef struct packed {
        logic [6:0] id;
        logic [1:0] status;
    } write_result;
    logic [6:0] issued0[$], issued1[$];
    write_result returned0[$], returned1[$];
    int owner = -1;
    bit saw_aw, saw_w;
    logic [6:0] original_id;
    bit [1:0] aw_taken, w_taken;
    bit b_taken;
    int complete_count, return_count, deliver_count;
    int seed, cycle;
    int unsigned random_state;

    function automatic int outstanding(int client);
        return client == 0 ? issued0.size() : issued1.size();
    endfunction

    function automatic int unsigned random_word();
        random_state ^= random_state << 13;
        random_state ^= random_state >> 17;
        random_state ^= random_state << 5;
        return random_state;
    endfunction

    task automatic check(bit condition, string message);
        if (!condition) $fatal(1, "seed %0d cycle %0d: %s", seed, cycle, message);
    endtask

    task automatic tick();
        write_result result;
        int aw_client, w_client, client;
        bit mem_aw, mem_w;
        #1;
        cycle++;
        if (!reset_n) begin
            check(!memory_req.awvalid && !memory_req.wvalid && !memory_req.bready &&
                  !rsp[0].bvalid && !rsp[1].bvalid, "handshake exposed in reset");
            issued0.delete();
            issued1.delete();
            returned0.delete();
            returned1.delete();
            owner = -1;
            saw_aw = 0;
            saw_w = 0;
        end
        aw_taken = '0;
        w_taken = '0;
        b_taken = 0;
        if (reset_n) begin
            for (int c = 0; c < 2; c++) begin
                aw_taken[c] = rsp[c].awready && req[c].awvalid;
                w_taken[c] = rsp[c].wready && req[c].wvalid;
                if (rsp[c].bvalid) begin
                    check((c == 0 ? returned0.size() : returned1.size()) != 0, "unsolicited client response");
                    result = c == 0 ? returned0[0] : returned1[0];
                    check({rsp[c].bid, rsp[c].bresp} == result, "response owner, original ID or status changed");
                    if (req[c].bready) begin
                        result = c == 0 ? returned0.pop_front() : returned1.pop_front();
                        deliver_count++;
                    end
                end
            end
            mem_aw = memory_req.awvalid && memory_rsp.awready;
            mem_w = memory_req.wvalid && memory_rsp.wready;
            check(int'(aw_taken[0]) + int'(aw_taken[1]) == int'(mem_aw), "address accepted by wrong number of clients");
            check(int'(w_taken[0]) + int'(w_taken[1]) == int'(mem_w), "data accepted by wrong number of clients");
            aw_client = aw_taken[0] ? 0 : 1;
            w_client = w_taken[0] ? 0 : 1;
            if (mem_aw || mem_w) begin
                client = mem_aw ? aw_client : w_client;
                if (owner == -1) begin
                    check(outstanding(client) < 16, "admitted from full registered credits");
                    owner = client;
                end
                check(owner == client && (!mem_w || w_client == owner), "split write changed owner");
                if (mem_aw) begin
                    check(!saw_aw && memory_req.awid == 7'(owner) &&
                          memory_req.awaddr == req[owner].awaddr, "duplicate or corrupted address");
                    saw_aw = 1;
                    original_id = req[owner].awid;
                end
                if (mem_w) begin
                    check(!saw_w && memory_req.wdata == req[owner].wdata &&
                          memory_req.wstrb == req[owner].wstrb, "duplicate or corrupted data");
                    saw_w = 1;
                end
            end
            b_taken = memory_rsp.bvalid && memory_req.bready;
            if (b_taken) begin
                client = int'(memory_rsp.bid);
                check(client < 2 && outstanding(client) > 0, "accepted invalid or unowned BID");
                result.id = client == 0 ? issued0.pop_front() : issued1.pop_front();
                result.status = memory_rsp.bresp;
                if (client == 0) returned0.push_back(result);
                else returned1.push_back(result);
                return_count++;
            end
            if (saw_aw && saw_w) begin
                if (owner == 0) issued0.push_back(original_id);
                else issued1.push_back(original_id);
                owner = -1;
                saw_aw = 0;
                saw_w = 0;
                complete_count++;
            end
        end
        clk = 1;
        #1;
        clk = 0;
        #1;
    endtask

    task automatic offer(int client, int tag);
        req[client].awvalid = 1;
        req[client].wvalid = 1;
        req[client].awid = 7'(tag * 13 + client * 3);
        req[client].awaddr = 64'd32 * (64'(tag) * 2 + 64'(client));
        req[client].wdata = {8{32'(tag * 3511 + client)}};
        req[client].wstrb = 32'hfedcba98 ^ 32'(tag);
    endtask

    task automatic drop_accepted();
        for (int c = 0; c < 2; c++) begin
            if (aw_taken[c]) req[c].awvalid = 0;
            if (w_taken[c]) req[c].wvalid = 0;
        end
    endtask

    task automatic reset();
        reset_n = 0;
        req[0] = '0;
        req[1] = '0;
        memory_rsp = '0;
        tick();
        reset_n = 1;
        tick();
        check(idle && !fault, "reset failed to clear transaction or fault");
        req[0].bready = 1;
        req[1].bready = 1;
        memory_rsp.awready = 1;
        memory_rsp.wready = 1;
    endtask

    task automatic drive_b(int client, logic [1:0] status);
        memory_rsp.bvalid = 1;
        memory_rsp.bid = 7'(client);
        memory_rsp.bresp = status;
    endtask

    task automatic drain();
        req[0].bready = 1;
        req[1].bready = 1;
        repeat (256) begin
            if (!memory_rsp.bvalid) begin
                if (outstanding(0) != 0) drive_b(0, 2);
                else if (outstanding(1) != 0) drive_b(1, 3);
            end
            tick();
            if (b_taken) memory_rsp.bvalid = 0;
            if (outstanding(0) == 0 && outstanding(1) == 0 &&
                returned0.size() == 0 && returned1.size() == 0) begin
                #1;
                check(idle && !fault, "drain failed to reach idle");
                return;
            end
        end
        $fatal(1, "drain timeout");
    endtask

    task automatic full_credit(int client);
        reset();
        req[client].bready = 0;
        for (int i = 0; i < 16; i++) begin
            offer(client, i);
            tick();
            check(aw_taken[client] && w_taken[client], "failed to fill 16 credits");
            drop_accepted();
        end
        check(outstanding(client) == 16, "scoreboard did not reach 16 credits");
        offer(client, 16);
        tick();
        check(!memory_req.awvalid && !memory_req.wvalid, "request escaped full credits");
        drive_b(client, 1);
        tick();
        check(b_taken && !aw_taken[client] && !w_taken[client], "same-cycle B retirement admitted a full client");
        memory_rsp.bvalid = 0;
        tick();
        check(aw_taken[client] && w_taken[client], "released credit unusable the next cycle");
        check(outstanding(client) == 16, "next-cycle admission failed to refill credits");
        drop_accepted();
        drain();
    endtask

    task automatic locked_grant(bit address_first);
        reset();
        offer(0, 21);
        memory_rsp.awready = address_first;
        memory_rsp.wready = !address_first;
        tick();
        check(aw_taken[0] == address_first && w_taken[0] == !address_first, "first split half failed");
        drop_accepted();
        offer(1, 22);
        admit = 0;
        memory_rsp.awready = 1;
        memory_rsp.wready = 1;
        tick();
        check(aw_taken[0] == !address_first && w_taken[0] == address_first &&
              !aw_taken[1] && !w_taken[1], "locked grant lost while admit was deasserted");
        drop_accepted();
        tick();
        check(!aw_taken[1] && !w_taken[1], "new write ignored admit");
        admit = 1;
        tick();
        check(aw_taken[1] && w_taken[1], "competing client did not advance after unlock");
        drop_accepted();
        drain();
    endtask

    task automatic bad_bid(int bid);
        reset();
        offer(0, 44);
        tick();
        drop_accepted();
        offer(0, 45);
        drive_b(bid, 0);
        tick();
        check(!b_taken && !aw_taken[0] && !w_taken[0] && fault, "bad BID escaped fault gating");
        memory_rsp.bvalid = 0;
        tick();
        check(fault && !aw_taken[0] && !w_taken[0], "fault did not remain sticky");
        reset();
        offer(0, 46);
        tick();
        check(aw_taken[0] && w_taken[0], "post-reset write did not recover");
        drop_accepted();
        drain();
    endtask

    task automatic reset_busy();
        reset();
        req[0].bready = 0;
        offer(0, 51);
        tick();
        drop_accepted();
        drive_b(0, 0);
        memory_rsp.wready = 0;
        offer(1, 52);
        tick();
        check(b_taken && aw_taken[1] && !w_taken[1], "reset scenario missing buffered response or partial write");
        reset_n = 0;
        #1;
        check(!rsp[0].bvalid && !memory_req.awvalid && !memory_req.wvalid &&
              !memory_req.bready, "reset failed before the clock edge");
        reset();
        offer(1, 53);
        tick();
        check(aw_taken[1] && w_taken[1], "reset left a stale split-write lock");
        drop_accepted();
        drain();
    endtask

    task automatic randomized();
        int next_tag[2] = '{0, 0};
        reset();
        for (int i = 0; i < 2500; i++) begin
            for (int c = 0; c < 2; c++) begin
                if (!req[c].awvalid && !req[c].wvalid && next_tag[c] < 300 &&
                    (random_word() % 4 != 0)) begin
                    offer(c, next_tag[c]);
                    next_tag[c]++;
                end
                req[c].bready = (random_word() % 4 != 0);
            end
            memory_rsp.awready = (random_word() % 4 != 0);
            memory_rsp.wready = (random_word() % 3 != 0);
            if (!memory_rsp.bvalid && random_word() % 3 != 0) begin
                int candidate;
                candidate = int'(random_word() & 1);
                if (outstanding(candidate) == 0) candidate = 1 - candidate;
                if (outstanding(candidate) != 0) drive_b(candidate, 2'(random_word()));
            end
            tick();
            check(!fault, "valid random traffic raised a protocol fault");
            drop_accepted();
            if (b_taken) memory_rsp.bvalid = 0;
        end
        for (int c = 0; c < 2; c++)
            check(next_tag[c] == 300 && !req[c].awvalid && !req[c].wvalid,
                  "random traffic did not finish all writes");
        drain();
    endtask

    initial begin
        if (!$value$plusargs("seed=%d", seed)) seed = 111;
        check(seed != 0, "seed must be nonzero");
        random_state = 32'(seed);
        full_credit(0);
        full_credit(1);
        locked_grant(1);
        locked_grant(0);
        bad_bid(127);
        bad_bid(1);
        reset_busy();
        randomized();
        check(complete_count == 644 && return_count == 642 && deliver_count == 641,
              $sformatf("unexpected scoreboard totals issued=%0d returned=%0d delivered=%0d",
                        complete_count, return_count, deliver_count));
        $display("PASS seed=%0d cycles=%0d issued=%0d returned=%0d delivered=%0d",
                 seed, cycle, complete_count, return_count, deliver_count);
        $finish;
    end
endmodule
