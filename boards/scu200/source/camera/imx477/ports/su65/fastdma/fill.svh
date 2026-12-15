                FILL: if (stopping) phase <= posted && !force_stop ? FENCE : IDLE;
                      else if (bad_line) phase <= FAULT;
                      else if (take_line) begin
                    payload <= assembled;
                    produced <= produced + CW'(line_count);
                    end_seen <= line_last;
                    phase <= HEAD;
                    if (!line_last && produced + CW'(32) == capacity) begin
                        overflow <= 1;
                        result_status <= 8'd4;
                        discard_left <= CW'(MAX_BYTES) - capacity;
                    end
                end
