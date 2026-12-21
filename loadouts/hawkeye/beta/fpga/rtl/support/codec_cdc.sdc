hawkeye_bound_pair {p4_v2.dut|engines[0].core|decoder|bridge|ar|queue} w_gray wgray_r1 src_clock_period {0 1 2}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|decoder|bridge|aw|queue} w_gray wgray_r1 src_clock_period {0 1 2}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|decoder|bridge|b|queue} w_gray wgray_r1 src_clock_period {0 1 2 3 4 5}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|decoder|bridge|r|queue} w_gray wgray_r1 src_clock_period {0 1 2 3}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|decoder|bridge|w|queue} w_gray wgray_r1 src_clock_period {0 1 2 3}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|reader|lanes[0].pixels} w_gray wgray_r1 src_clock_period {0 1 2 3 4 5 6 7}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|reader|lanes[1].pixels} w_gray wgray_r1 src_clock_period {0 1 2 3 4 5 6 7}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|reader|lanes[2].pixels} w_gray wgray_r1 src_clock_period {0 1 2 3 4 5 6 7}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|writer|aw_queue|queue} w_gray wgray_r1 src_clock_period {0 1 2}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|writer|b_queue|queue} w_gray wgray_r1 src_clock_period {0 1 2 3 4 5}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|writer|w_queue|queue} w_gray wgray_r1 src_clock_period {0 1 2 3}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|decoder|bridge|ar|queue} r_gray rgray_w1 src_clock_period {0 1 2}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|decoder|bridge|aw|queue} r_gray rgray_w1 src_clock_period {0 1 2}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|decoder|bridge|b|queue} r_gray rgray_w1 src_clock_period {0 1 2 3 4 5}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|decoder|bridge|r|queue} r_gray rgray_w1 src_clock_period {0 1 2 3}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|decoder|bridge|w|queue} r_gray rgray_w1 src_clock_period {0 1 2 3}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|reader|lanes[0].pixels} r_gray rgray_w1 src_clock_period {0 1 2 3 4 5 6 7}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|reader|lanes[1].pixels} r_gray rgray_w1 src_clock_period {0 1 2 3 4 5 6 7}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|reader|lanes[2].pixels} r_gray rgray_w1 src_clock_period {0 1 2 3 4 5 6 7}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|writer|aw_queue|queue} r_gray rgray_w1 src_clock_period {0 1 2}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|writer|b_queue|queue} r_gray rgray_w1 src_clock_period {0 1 2 3 4 5}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|writer|w_queue|queue} r_gray rgray_w1 src_clock_period {0 1 2 3}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|reader|reader_mailbox|complete} src_payload dst_payload dst_clock_period {0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 36 37 38 39 40 41 42 43 44 45 46 47 48 49 50 51 52 53 54 55 56 57 58 59 60 61 62 63 64 65 66 67 68 69 70 71 72 73 74 75 76 77 78 79 80 81 82 83 84 85 86 87 88 89 90 91 92 93 94 95 96 97 98 99 100 101 102 103 104 105 106 107 108 109 110 111 112 113 114 115 116 117 118 119 120 121 122 123 124 125 126 127 128 129 130 131 132 133 134 135 136 137 138 139 140 141 142 143 144 145 146 147 148 149 150 151 152 153 154 155 156 157 158 159}
hawkeye_bound_pair {p4_v2.dut|engines[0].core|reader|reader_mailbox|submit} src_payload dst_payload dst_clock_period {32 33 34 35 36 37 38 39 40 41 42 43 44 45 46 47 48 49 50 51 52 53 54 55 56 57 58 59 60 61 62 63 64 65 66 67 68 69 70 71 72 73 74 75 76 77 78 79 80 81 82 83 84 85 86 87 88 89 90 91 92 93 94 95 96 97 98 99 100 101 102 103 104 105 106 107 108 109 110 111 112 113 114 115 116 117 118 119 120 121 122 123 124 125 126 127 128 129 130 131 132 133 134 135 136 137 138 139 140 141 142 143 144 145 146 147 148 149 150 151 152 153 154 155 156 157 158 159 160 161 162 163 164 165 166 167 168 169 170 171 172 173 174 175 176 177 178 179 180 181 182 183 184 185 186 187 188 189 190 191 192 193 194 195 196 197 198 199 200 201 202 203 204 205 206 207 208 209 210 211 212 213 214 215 216 217 218 219 220 221 222 223 224 225 226 227}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|decoder|bridge|ar|queue} w_gray wgray_r1 src_clock_period {0 1 2}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|decoder|bridge|aw|queue} w_gray wgray_r1 src_clock_period {0 1 2}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|decoder|bridge|b|queue} w_gray wgray_r1 src_clock_period {0 1 2 3 4 5}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|decoder|bridge|r|queue} w_gray wgray_r1 src_clock_period {0 1 2 3}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|decoder|bridge|w|queue} w_gray wgray_r1 src_clock_period {0 1 2 3}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|reader|lanes[0].pixels} w_gray wgray_r1 src_clock_period {0 1 2 3 4 5 6 7}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|reader|lanes[1].pixels} w_gray wgray_r1 src_clock_period {0 1 2 3 4 5 6 7}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|reader|lanes[2].pixels} w_gray wgray_r1 src_clock_period {0 1 2 3 4 5 6 7}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|writer|aw_queue|queue} w_gray wgray_r1 src_clock_period {0 1 2}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|writer|b_queue|queue} w_gray wgray_r1 src_clock_period {0 1 2 3 4 5}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|writer|w_queue|queue} w_gray wgray_r1 src_clock_period {0 1 2 3}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|decoder|bridge|ar|queue} r_gray rgray_w1 src_clock_period {0 1 2}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|decoder|bridge|aw|queue} r_gray rgray_w1 src_clock_period {0 1 2}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|decoder|bridge|b|queue} r_gray rgray_w1 src_clock_period {0 1 2 3 4 5}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|decoder|bridge|r|queue} r_gray rgray_w1 src_clock_period {0 1 2 3}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|decoder|bridge|w|queue} r_gray rgray_w1 src_clock_period {0 1 2 3}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|reader|lanes[0].pixels} r_gray rgray_w1 src_clock_period {0 1 2 3 4 5 6 7}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|reader|lanes[1].pixels} r_gray rgray_w1 src_clock_period {0 1 2 3 4 5 6 7}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|reader|lanes[2].pixels} r_gray rgray_w1 src_clock_period {0 1 2 3 4 5 6 7}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|writer|aw_queue|queue} r_gray rgray_w1 src_clock_period {0 1 2}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|writer|b_queue|queue} r_gray rgray_w1 src_clock_period {0 1 2 3 4 5}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|writer|w_queue|queue} r_gray rgray_w1 src_clock_period {0 1 2 3}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|reader|reader_mailbox|complete} src_payload dst_payload dst_clock_period {0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 36 37 38 39 40 41 42 43 44 45 46 47 48 49 50 51 52 53 54 55 56 57 58 59 60 61 62 63 64 65 66 67 68 69 70 71 72 73 74 75 76 77 78 79 80 81 82 83 84 85 86 87 88 89 90 91 92 93 94 95 96 97 98 99 100 101 102 103 104 105 106 107 108 109 110 111 112 113 114 115 116 117 118 119 120 121 122 123 124 125 126 127 128 129 130 131 132 133 134 135 136 137 138 139 140 141 142 143 144 145 146 147 148 149 150 151 152 153 154 155 156 157 158 159}
hawkeye_bound_pair {p4_v2.dut|engines[1].core|reader|reader_mailbox|submit} src_payload dst_payload dst_clock_period {32 33 34 35 36 37 38 39 40 41 42 43 44 45 46 47 48 49 50 51 52 53 54 55 56 57 58 59 60 61 62 63 64 65 66 67 68 69 70 71 72 73 74 75 76 77 78 79 80 81 82 83 84 85 86 87 88 89 90 91 92 93 94 95 96 97 98 99 100 101 102 103 104 105 106 107 108 109 110 111 112 113 114 115 116 117 118 119 120 121 122 123 124 125 126 127 128 129 130 131 132 133 134 135 136 137 138 139 140 141 142 143 144 145 146 147 148 149 150 151 152 153 154 155 156 157 158 159 160 161 162 163 164 165 166 167 168 169 170 171 172 173 174 175 176 177 178 179 180 181 182 183 184 185 186 187 188 189 190 191 192 193 194 195 196 197 198 199 200 201 202 203 204 205 206 207 208 209 210 211 212 213 214 215 216 217 218 219 220 221 222 223 224 225 226 227}
