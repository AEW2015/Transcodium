#include "Vavc_uhd_syntax_row_ledger.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
struct Macroblock { unsigned address; uint64_t metadata; unsigned header_commands; bool terminal; };

void require(bool good, const char* reason) {
    if (!good) throw std::runtime_error(reason);
}

void tick(Vavc_uhd_syntax_row_ledger& dut) {
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void start(Vavc_uhd_syntax_row_ledger& dut, unsigned address, unsigned epoch) {
    dut.slice_start = 1;
    dut.first_mb = address;
    dut.slice_epoch = epoch;
    dut.eval();
    require(!dut.response_valid && !dut.query_ready && !dut.commit_ready, "slice change exposed a previous epoch");
    tick(dut);
    dut.slice_start = 0;
    dut.eval();
    require(dut.active && dut.query_ready && !dut.protocol_fault, "clean slice cannot claim its first macroblock");
}

void offer(Vavc_uhd_syntax_row_ledger& dut, unsigned address, unsigned epoch) {
    require(dut.query_ready && !dut.commit_ready && !dut.response_valid, "new syntax claim lacked credit");
    dut.query_valid = 1;
    dut.query_mb = address;
    dut.query_epoch = epoch;
    tick(dut);
    dut.query_valid = 0;
    dut.eval();
}

void check_top(const Vavc_uhd_syntax_row_ledger& dut, unsigned address, unsigned epoch, bool above, uint64_t metadata) {
    require(dut.response_valid && dut.response_mb == address && dut.response_epoch == epoch && !dut.query_ready &&
            !dut.commit_ready && dut.top_available == above && dut.top_metadata == metadata,
            "incorrect held tag, previous-row word or availability");
}

void consume(Vavc_uhd_syntax_row_ledger& dut) {
    dut.response_ready = 1;
    tick(dut);
    dut.response_ready = 0;
    dut.eval();
    require(!dut.response_valid && !dut.query_ready && dut.commit_ready, "query retirement did not transfer writer ownership");
}

void commit(Vavc_uhd_syntax_row_ledger& dut, unsigned epoch, const Macroblock& mb) {
    dut.commit_valid = 1;
    dut.commit_epoch = epoch;
    dut.commit_mb = mb.address;
    dut.commit_metadata = mb.metadata;
    dut.commit_last = mb.terminal;
    tick(dut);
    dut.commit_valid = 0;
    dut.eval();
}
}  // namespace

int main(int argc, char** argv) try {
    require(argc == 2, "expected original prepared syntax words");
    std::ifstream input(argv[1]);
    std::vector<Macroblock> blocks;
    Macroblock mb{};
    while (input >> mb.address >> std::hex >> mb.metadata >> std::dec >> mb.header_commands >> mb.terminal)
        blocks.push_back(mb);
    require(blocks.size() == 4080 && blocks.front().address == 12000 && blocks.back().address == 16079 &&
            blocks.back().terminal, "wrong original VCL4 coverage");

    Vavc_uhd_syntax_row_ledger dut;
    dut.rst = 1;
    dut.abort_slice = dut.slice_start = dut.query_valid = dut.response_ready = dut.commit_valid = 0;
    tick(dut);
    dut.rst = 0;
    start(dut, blocks.front().address, 19);
    unsigned stalls = 0, read_above = 0, wraps = 0;
    for (unsigned index = 0; index < blocks.size(); ++index) {
        const auto block = blocks[index];
        const bool above = index >= 240;
        const uint64_t expected = above ? blocks[index - 240].metadata : 0;
        require(block.address == 12000 + index && block.terminal == (index + 1 == blocks.size()),
                "incorrect source address or premature terminal");
        offer(dut, block.address, 19);
        const unsigned hold = (3 * index + block.header_commands) % 5;
        for (unsigned cycle = 0; cycle <= hold; ++cycle) {
            check_top(dut, block.address, 19, above, expected);
            if (cycle < hold) tick(dut);
        }
        consume(dut);
        if (index % 7 == 0) {
            tick(dut);
            require(dut.commit_ready && !dut.response_valid && !dut.query_ready, "delay allowed two in-flight syntax claims");
        }
        commit(dut, 19, block);
        require(!dut.protocol_fault, "legal original macroblock commit faulted");
        stalls += hold;
        read_above += above;
        wraps += above && index % 240 == 0;
    }
    require(!dut.active && !dut.query_ready && !dut.commit_ready && !dut.response_valid,
            "positive terminal admitted another syntax owner");

    start(dut, 12000, 20);
    offer(dut, 12000, 20);
    check_top(dut, 12000, 20, false, 0);
    dut.abort_slice = 1;
    dut.eval();
    require(!dut.response_valid && !dut.commit_ready, "aborted epoch leaked a held response");
    tick(dut);
    dut.abort_slice = 0;
    start(dut, 12000, 21);
    offer(dut, 12000, 20);
    require(dut.protocol_fault && !dut.active && !dut.response_valid, "stale request epoch was accepted");

    start(dut, 12000, 22);
    offer(dut, 12000, 22);
    check_top(dut, 12000, 22, false, 0);
    consume(dut);
    commit(dut, 21, blocks.front());
    require(dut.protocol_fault && !dut.active, "stale commit epoch was accepted");

    start(dut, 12000, 23);
    offer(dut, 12001, 23);
    require(dut.protocol_fault && !dut.active && !dut.response_valid, "wrong absolute address claimed a row slot");
    start(dut, 12000, 24);
    offer(dut, 12000, 24);
    check_top(dut, 12000, 24, false, 0);
    consume(dut);
    auto terminal = blocks.front();
    terminal.terminal = true;
    commit(dut, 24, terminal);
    require(!dut.active && !dut.protocol_fault, "fresh epoch failed to commit independently");

    std::cout << "SONY_SYNTAX_ROW_LEDGER_PASS macroblocks=" << blocks.size() << " above=" << read_above
              << " first_row=240 wraps=" << wraps << " stalled_response_cycles=" << stalls
              << " abort_with_response=1 stale_epoch_rejected=2 wrong_addr_rejected=1 terminal_closed=1\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
