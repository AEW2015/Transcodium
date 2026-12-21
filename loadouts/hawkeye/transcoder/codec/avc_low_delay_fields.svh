localparam logic [7:0] PredictedPrefix [11] = '{0, 0, 0, 1, 8'h09, 8'h30, 0, 0, 0, 1, 8'h41};

function automatic logic [17:0] predicted_slice_header(input logic [3:0] picture_number);
    // first MB ue(0), P ue(5), PPS ue(0), 4-bit frame_num,
    // three false flags, QP delta se(0), deblock ue(1).
    return {7'b1001101, picture_number, 7'b0001010};
endfunction
