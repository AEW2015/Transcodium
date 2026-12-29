`timescale 1ns/1ps
module mv_shell(input logic clk,reset,accept,horiz,
 input logic signed [6:0] delta,secondary,
 output logic [3:0] sym, output logic [4:0] n,
 output logic [14:0] low,high, output logic literal,done);
 // Components in half-luma units. The supported shell has L1 <= 63.
 typedef enum logic[3:0] {SSET,CLASS,OFFSET,PAIR,PAIR1,EXTRA,AXIS,SIGN_Y,SIGN_X} state_t;
 state_t s;
 wire signed [6:0] x=horiz?delta:secondary;
 wire signed [6:0] y=horiz?secondary:delta;
 wire [5:0] ax=x[6]?-x[5:0]:x[5:0];
 wire [5:0] ay=y[6]?-y[5:0]:y[5:0];
 wire [5:0] mag=ax+ay;
 wire [5:0] pair_idx=ax<ay?ax:ay;
 wire [4:0] count=mag[5:1]-1'b1;
 wire [4:0] remain=pair_idx[4:0]-5'd2;
 wire [2:0] length=count[4]?5:count[3]?4:count[2]?3:count[1]?2:1;
 wire [4:0] cutoff=(5'd1<<length)-count;
 wire [4:0] code=remain<cutoff?remain:remain+cutoff;
 wire [2:0] code_len=remain<cutoff?length-1'b1:length;
 wire state_t sign_state=ay!=0?SIGN_Y:SIGN_X;
 wire state_t axis_state=ax==ay?sign_state:AXIS;
 logic [2:0] idx,cls;
 assign done=s==SIGN_X || (s==SIGN_Y&&ax==0);
  always_comb begin
    cls=mag[5]?5:mag[4]?4:mag[3]?3:mag[2]?2:mag[1]?1:0;
    n=2; sym=0; high=0; literal=0;
    case(s)
      SSET: high=31579;
      CLASS: begin
        n=7; sym={1'b0,cls};
        case(cls)
          0: high=4324;
          1: high=15300;
          2: high=23690;
          3: high=28697;
          4: high=31282;
          default: high=32359;
        endcase
      end
      OFFSET: begin
        sym[0]=mag[idx];
        case(cls)
          0: high=14587;
          1: high=20966;
          2: begin
            high=13189; literal=(idx!=0);
            sym[0]=({1'b0,mag[1:0]}!=idx);
          end
          default: case(idx)
            0: high=17943;
            1: high=18934;
            2: high=18928;
            3: high=18696;
            default: high=19044;
          endcase
        endcase
      end
      PAIR: begin high=5663;sym[0]=pair_idx!=0;end
      PAIR1: begin high=4856;sym[0]=pair_idx!=1;end
      EXTRA: begin literal=1;sym[0]=code[idx];end
      AXIS: begin
        high=cls==0?13445:cls==1?13541:cls==2?14045:12888;
        sym[0]=ax>ay;
      end
      SIGN_Y: begin literal=1; sym[0]=y[6]; end
      SIGN_X: begin literal=1; sym[0]=x[6]; end
      default: ;
    endcase
    low=high;
    if(s==CLASS) case(cls)
      1: low=4324;
      2: low=15300;
      3: low=23690;
      4: low=28697;
      default: low=31282;
    endcase
  end

 always_ff @(posedge clk)begin
   if(reset)begin s<=SSET;idx<=0;end
   else if(accept)case(s)
        SSET: s<=CLASS;
        CLASS: begin idx<=0; s<=OFFSET; end
        OFFSET: begin
          if(cls<2 || (cls==2 ? (!sym[0]||idx==2) : idx+1'b1==cls))
            s<=mag>1?PAIR:AXIS;
          idx<=idx+1'b1;
        end
        PAIR: s<=pair_idx==0 || mag[5:1]==1 ? axis_state : PAIR1;
        PAIR1: begin
           s<=pair_idx==1 || mag[5:1]==2 ? axis_state : EXTRA;
           idx<=code_len-1'b1;
        end
        EXTRA: begin
           if(idx==0)s<=axis_state;
           idx<=idx-1'b1;
        end
        AXIS: s<=sign_state;
        SIGN_Y: s<=ax==0?SSET:SIGN_X;

     default:s<=SSET;
   endcase
 end
endmodule
