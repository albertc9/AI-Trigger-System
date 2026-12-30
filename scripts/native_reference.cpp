#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <string>
#include "cnn_core.h"
#include "calibration_reference.h"

// The core input type truncates and wraps. The system rounds and saturates each
// ADC code first, so the reference does the same with this type.
using system_sample_t = ap_fixed<10, 5, AP_RND, AP_SAT_SYM>;
static_assert(result_t::value_type::width == score_width, "CNN_SCORE_WIDTH differs from the core");

namespace nnet {
bool trace_enabled = false;
std::map<std::string, void *> *trace_outputs = nullptr;
size_t trace_type_size = sizeof(double);
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    // Independently exercise the actual generated native input type for every
    // raw ADC code, including negative ties and both saturation limits.
    std::ofstream conversion("adc_conversion.txt");
    for (unsigned channel = 0; channel < 4; ++channel) {
    for (int raw = -2048; raw <= 2047; ++raw) {
        waveform_fixed_x8_t word;
        word[0] = system_sample_t(static_cast<double>(raw) * calibration_gains[channel] / 64.0);
        ap_int<10> code = word[0].range(9, 0);
        conversion << code.to_int() << '\n';
    }
    }
    const unsigned windows = std::stoul(argv[1]);
    std::ifstream source("features.f32", std::ios::binary);
    std::ofstream packed("all_input.hex"), expected("all_expected.hex");
    if (!source || !packed || !expected) return 3;
    packed << std::hex << std::setfill('0');
    expected << std::hex << std::setfill('0');
    for (unsigned frame = 0; frame < windows; ++frame) {
        hls::stream<waveform_fixed_x8_t> input;
        hls::stream<result_t> output;
        for (unsigned w = 0; w < 32; ++w) {
            waveform_fixed_x8_t word;
            for (unsigned s = 0; s < 32; ++s) {
                float sample;
                if (!source.read(reinterpret_cast<char *>(&sample), sizeof(sample))) return 4;
                word[s] = system_sample_t(sample);
            }
            for (int s = 31; s >= 0; --s) {
                ap_int<10> code = word[s].range(9, 0);
                ap_int<16> slot = code;
                packed << std::setw(4) << slot.range(15, 0).to_uint();
            }
            packed << '\n';
            input.write(word);
        }
        cnn_core(input, output);
        if (!input.empty() || output.size() != 1) return 5;
        result_t score = output.read();
        expected << std::setw(8) << score[0].range(score_width - 1, 0).to_uint() << '\n';
    }
    char extra;
    if (source.read(&extra, 1)) return 6;
    std::cout << "PASS C++ reference windows=" << windows << '\n';
    return 0;
}
