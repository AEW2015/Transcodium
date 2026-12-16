`timescale 1ns/1ps
// Drive accepted luma words only. A frame boundary clears the accumulators,
// but the most recent complete comparison supplies the next reference.
module av2_luma_step_tb;
    logic clk = 0, clear = 1, accept = 0, promote;
    logic [10:0] x, y;
    logic [7:0] sample;
    av2_luma_step dut (.*);
    always #5 clk = !clk;

    integer cycle = 0, due = -1, expected = 0, accepted = 0;
    integer frames = 0, pulses = 0, stalls = 0, latest = 0;
    task automatic drive(input bit reset_frame, valid, input integer word_no, level);
        begin
            @(negedge clk);
            clear = reset_frame;
            accept = valid;
            x = 4*(word_no%480);
            y = word_no/480;
            sample = level;
            @(posedge clk);
            #1;
            cycle++;
            if (reset_frame) begin
                due = -1;
                accepted = 0;
            end else if (valid) begin
                accepted++;
                // The last word of row 8 enters a two-cycle decision pipeline.
                if (accepted == 3840) due = cycle+2;
            end else stalls++;
            // The first picture after power-up is a forced key. Its previous
            // sums are unspecified, so ignore only its single comparison slot.
            if (cycle == due && expected < 0) begin
                if (frames != 1) $fatal(1,"unexpected unseeded comparison");
            end else if (cycle == due && expected == 1) begin
                if (promote !== 1) $fatal(1,"missing promotion at frame %0d",frames);
                if (accepted >= 16*480) $fatal(1,"promotion arrived too late");
                if (accepted > latest) latest = accepted;
                pulses++;
            end else if (promote !== 0)
                $fatal(1,"unexpected promotion frame %0d cycle %0d due %0d",frames,cycle,due);
        end
    endtask

    // Each band spans 480 pixels, or 120 accepted words per row. Perturb
    // the final sample by one to distinguish an inclusive sum threshold
    // from a rounded average. Rows 8..15 must not generate another pulse.
    task automatic picture(input integer a, b, c, d, last_delta, decision, pause);
        integer level;
        begin
            frames++;
            expected = decision;
            drive(1,0,0,0);
            for (integer i=0; i<16*480; i++) begin
                case ((i%480)/120)
                    0: level = a;
                    1: level = b;
                    2: level = c;
                    3: level = d;
                endcase
                if (i == 3839) level += last_delta;
                if (i >= 3840) level = 255-level;
                if (pause && (i%13 == 0 || i%120 == 119))
                    drive(0,0,i,255-level);
                drive(0,1,i,level);
                // A stalled copy of the last coordinate must not retrigger
                // or stop the comparison pipeline.
                if (pause && i == 3839) repeat (5) drive(0,0,i,255-level);
            end
            repeat (3) drive(0,0,3839,255);
        end
    endtask

    task automatic interrupt_frame(input integer words, gap);
        begin
            expected = 0;
            drive(1,0,0,0);
            for (integer i=0; i<words; i++) drive(0,1,i,255);
            repeat (gap) drive(0,0,3839,255);
            // A clear coincident with another valid word cancels in-flight work.
            drive(1,1,3839,255);
            repeat (5) drive(0,0,3839,255);
        end
    endtask

    initial begin
        picture(64,64,64,64,0,-1,0);
        picture(80,80,80,80,-1,0,1);       // +15359 in band 3
        picture(96,96,96,96,-1,1,0);       // +15360 in every band
        picture(112,112,112,112,-1,1,1);   // consecutive rise, stalled
        picture(96,96,96,96,0,0,0);        // -15359 in band 3
        picture(80,80,80,80,0,1,1);        // -15360 in every band
        picture(64,64,64,64,0,1,0);
        picture(64,64,64,64,0,0,1);
        picture(80,48,80,48,0,0,1);        // opposite sign across bands
        picture(96,64,96,64,0,1,0);
        picture(112,80,112,64,0,0,1);      // three changing bands
        picture(0,0,0,0,0,1,0);
        picture(255,255,255,255,0,1,1);    // largest positive signed delta
        picture(0,0,0,0,0,1,0);            // largest negative signed delta
        interrupt_frame(2301,0);
        picture(16,16,16,16,0,1,0);        // still compared with all-zero frame
        interrupt_frame(3840,0);
        picture(17,17,17,17,0,0,1);
        interrupt_frame(3840,1);
        picture(18,18,18,18,0,0,0);
        // Each band independently vetoes a refresh when only the other
        // three rise. An isolated corner change must also be ignored.
        picture(18,34,34,34,0,0,1);
        picture(34,34,50,50,0,0,0);
        picture(50,50,50,66,0,0,1);
        picture(66,66,66,66,0,0,0);
        picture(255,66,66,66,0,0,0);
        picture(239,50,50,50,-1,1,1);      // -15361 in band 3
        picture(255,66,66,66,0,1,0);       // +15361 in band 3
        if (pulses != 11 || latest != 3842 || stalls == 0)
            $fatal(1,"incomplete coverage pulses=%0d latest=%0d stalls=%0d",pulses,latest,stalls);
        $display("AV2_LUMA_STEP_PASS frames=%0d pulses=%0d stalled_cycles=%0d latest_word=%0d",
                 frames,pulses,stalls,latest);
        $finish;
    end
endmodule
