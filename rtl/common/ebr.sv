`timescale 1ns/1ps
// Narrow test double for the inferred Nexus X18 case. The polarity is
// a board-test hypothesis, not an independently licensed vendor model.
module DP16K #(
    parameter string DATA_WIDTH_A="",DATA_WIDTH_B="",OUTREG_A="",OUTREG_B="",
    GSR="",RESETMODE_A="",RESETMODE_B="",CSDECODE_A="",CSDECODE_B=""
)(
    input wire CLKA,CLKB,CEA,CEB,WEA,WEB,RSTA,RSTB,
    input wire [2:0] CSA,CSB,
    input wire [17:0] DIA,DIB,
    input wire [13:0] ADA,ADB,
    output logic [17:0] DOA,DOB
);
    initial begin
        assert(DATA_WIDTH_A=="X18"&&DATA_WIDTH_B=="X18");
        assert(OUTREG_A=="BYPASSED"&&OUTREG_B=="BYPASSED");
        assert(CSDECODE_A=="000"&&CSDECODE_B=="000");
        assert(GSR=="DISABLED"&&RESETMODE_A=="SYNC"&&RESETMODE_B=="SYNC");
    end
    logic [17:0] mem[0:1023];
    always_ff @(posedge CLKA)begin
        assert(CLKB&&!RSTA&&!RSTB&&(&CSA)&&(&CSB)&&(&ADA[3:0])&&(&ADB[3:0]));
        if(CEA&&(&CSA))begin
            if(WEA)mem[ADA[13:4]]<=DIA;
            else DOA<=mem[ADA[13:4]];
        end
        if(CEB&&(&CSB))begin
            if(WEB)mem[ADB[13:4]]<=DIB;
            else DOB<=mem[ADB[13:4]];
        end
    end
endmodule
