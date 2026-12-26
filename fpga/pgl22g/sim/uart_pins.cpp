// One hex line in, one hex line out. The bridge knows only UART bit timing.
// It has no access to the frame protocol, memories or expected PE results.
#include "Vuart_replay.h"
#include <cstdio>
#include <iostream>
#include <string>
#include <stdexcept>

static constexpr int bit_ticks = UART_TICKS;
static_assert(bit_ticks >= 8);

struct SerialPins {
    Vuart_replay dut;
    int countdown = 0, bit = -1, silence = 0;
    unsigned byte = 0;
    std::string reply;

    void tick(bool rx) {
        dut.rx = rx;
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        ++silence;
        if (!dut.rst_n) return;
        if (bit < 0) {
            if (!dut.tx) {
                bit = 0;
                byte = 0;
                countdown = bit_ticks + bit_ticks / 2;
            }
        } else if (--countdown == 0) {
            countdown = bit_ticks;
            if (bit < 8) {
                byte |= unsigned(dut.tx) << bit++;
            } else {
                if (!dut.tx) throw std::runtime_error("bad UART TX stop bit");
                reply.push_back(static_cast<char>(byte));
                silence = 0;
                bit = -1;
            }
        }
    }

    void drive(bool level, int ticks) {
        while (ticks--) tick(level);
    }

    void exchange(const std::string &line) {
        if (line.size() % 2) throw std::runtime_error("odd hex input");
        reply.clear();
        for (size_t i = 0; i < line.size(); i += 2) {
            unsigned value = std::stoul(line.substr(i, 2), nullptr, 16);
            drive(false, bit_ticks);
            for (int b = 0; b < 8; ++b) drive((value >> b) & 1, bit_ticks);
            drive(true, bit_ticks);
        }
        // Bound both time to first byte (includes the RAM copy) and gaps.
        silence = 0;
        while (silence < (reply.empty() ? 1024 + 20 * bit_ticks : 20 * bit_ticks)) {
            tick(true);
            if (reply.size() > 5000) throw std::runtime_error("runaway UART TX");
        }
        for (unsigned char b : reply) std::printf("%02x", unsigned(b));
        std::puts("");
        std::fflush(stdout);
    }
};

int main(int argc, char **argv) {
    Verilated::commandArgs(argc, argv);
    SerialPins pins;
    pins.dut.rst_n = 0;
    pins.drive(true, 4);
    pins.dut.rst_n = 1;
    pins.drive(true, bit_ticks);
    std::string line;
    while (std::getline(std::cin, line)) pins.exchange(line);
    pins.dut.final();
}
