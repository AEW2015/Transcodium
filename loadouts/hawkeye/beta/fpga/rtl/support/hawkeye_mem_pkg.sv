package hawkeye_mem_pkg;
    typedef struct packed {
        logic awvalid;
        logic [63:0] awaddr;
        logic [6:0] awid;
        logic wvalid;
        logic [255:0] wdata;
        logic [31:0] wstrb;
        logic bready;
        logic arvalid;
        logic [63:0] araddr;
        logic [7:0] arlen;
        logic [6:0] arid;
        logic rready;
    } mem_request_t;

    typedef struct packed {
        logic awready;
        logic wready;
        logic bvalid;
        logic [1:0] bresp;
        logic [6:0] bid;
        logic arready;
        logic rvalid;
        logic rlast;
        logic [1:0] rresp;
        logic [6:0] rid;
        logic [255:0] rdata;
    } mem_response_t;
endpackage
