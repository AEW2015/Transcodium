#include "Vavc_cabac_context_rom.h"

#include <array>
#include <fstream>
#include <iostream>

static void tick(Vavc_cabac_context_rom& dut) {
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
}

int main(int argc, char** argv) {
    if (argc != 2) return 1;
    std::ofstream output(argv[1], std::ios::binary);
    Vavc_cabac_context_rom dut;
    dut.rst = 1;
    dut.req_valid = 1;
    dut.req_model = 0;
    dut.req_context = 0;
    tick(dut);
    if (dut.rsp_valid || dut.coeff_valid) return 1;
    dut.rst = 0;

    unsigned defined = 0;
    for (unsigned model = 0; model < 4; ++model) {
        dut.req_model = model;
        for (unsigned index = 0; index < 1024; ++index) {
            if (index % 17 == 0) {
                dut.req_valid = 0;
                tick(dut);
                if (dut.rsp_valid || dut.coeff_valid || dut.coeff_m || dut.coeff_n) return 1;
            }
            dut.req_valid = 1;
            dut.req_context = index;
            tick(dut);
            const bool expected_defined = index < 460 && index != 276 && (model != 0 || index < 11 || index > 59);
            if (!dut.rsp_valid || dut.coeff_valid != expected_defined) {
                std::cerr << "bad coefficient-valid for model " << model << " context " << index << '\n';
                return 1;
            }
            const std::array<unsigned char, 3> bytes{dut.coeff_valid, dut.coeff_m, dut.coeff_n};
            output.write(reinterpret_cast<const char*>(bytes.data()), bytes.size());
            defined += dut.coeff_valid;
        }
    }
    if (!output || defined != 1787) return 1;
    std::cout << "context coefficient ROM checked all 4096 addresses, " << defined << " defined\n";
    return 0;
}
