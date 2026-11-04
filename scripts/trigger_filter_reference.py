#!/usr/bin/env python3
"""Integer reference for the Trigger Filter: the exact RTL prediction.

The filter is a bit-exact port of gateware `sources/adc_frontend_hpf.sv` at
gateware commit e20c459. Coefficients and the seeded stimulus follow
`tests/adc_frontend_hpf/derive_lookahead.py` and `make_reference.py` there.
The serial floating-point SOS is the independent oracle: the integer
recurrence must stay within one ADC code of it.
"""
from fractions import Fraction
from pathlib import Path
import argparse
import math
import random

# Frozen serial sections [b0, b1, b2, a0, a1, a2] of the empirical amp/amphp fit.
SOS = (
    (0.73712158203125, -1.3087158203125, 0.664794921875, 1.0, -1.5552978515625, 0.793701171875),
    (1.0, -1.81640625, 0.81640625, 1.0, -1.43695068359375, 0.462646484375),
)
# Eight-sample look-ahead form of each section, Q16:
# y[n] = round((sum NUMERATOR[k] x[n-k] - A8 y[n-8] - A16 y[n-16]) / 2**16)
SECTIONS = (
    dict(numerator=(48308, -10635, -11314, -9156, -5261, -914, 2753, 5008, 28336,
                    -264, -2399, -3522, -3573, -2762, -1460, -78, 8645),
         a8=30839, a16=10321),
    dict(numerator=(65536, -24868, -12550, -6529, -3575, -2117, -1388, -1015, -44468,
                    15860, 7726, 3764, 1835, 895, 437, 214, 243),
         a8=-43651, a16=138),
)
STATE_FRACTION_BITS = 12
STATE_LIMIT = 1 << 26
LATENCY = 17
TRIGGER_CHANNELS = 4
RECORD_CHANNELS = 8
SAMPLES_PER_BEAT = 4
STIMULUS_BEATS = 4096


def derive_sections():
    """Recompute the Q16 look-ahead coefficients from SOS with exact fractions."""
    def convolve(a, b):
        out = [Fraction(0)] * (len(a) + len(b) - 1)
        for i, x in enumerate(a):
            for j, y in enumerate(b):
                out[i + j] += x * y
        return out

    def q16(x):
        return math.floor(x * 65536 + Fraction(1, 2))

    sections = []
    for row in SOS:
        b0, b1, b2, _, a1, a2 = map(Fraction, row)
        power = [Fraction(2), -a1]
        for _ in range(2, 9):
            power.append(-a1 * power[-1] - a2 * power[-2])
        d8 = [Fraction(0)] * 17
        d8[0], d8[8], d8[16] = Fraction(1), -power[8], a2 ** 8
        multiplier = []
        for k in range(15):
            multiplier.append(d8[k] - (a1 * multiplier[k - 1] if k >= 1 else 0)
                              - (a2 * multiplier[k - 2] if k >= 2 else 0))
        numerator = [q16(v) for v in convolve([b0, b1, b2], multiplier)]
        if b0 + b1 + b2 == 0:
            numerator[8] -= sum(numerator)  # keep an exact DC zero
        sections.append(dict(numerator=tuple(numerator), a8=q16(d8[8]), a16=q16(d8[16])))
    return tuple(sections)


def serial_oracle(samples):
    """Independent floating-point direct-form-II-transposed filter, ADC codes out."""
    result = []
    state = [[0.0, 0.0] for _ in SOS]
    for value in samples:
        for i, (b0, b1, b2, _, a1, a2) in enumerate(SOS):
            out = b0 * value + state[i][0]
            state[i][0] = b1 * value - a1 * out + state[i][1]
            state[i][1] = b2 * value - a2 * out
            value = out
        result.append(max(-2048, min(2047, math.floor(value + 0.5))))
    return result


def filter_samples(samples):
    """Exact integer recurrence of the RTL for one channel of accepted samples."""
    x = [value << STATE_FRACTION_BITS for value in samples]
    for section in SECTIONS:
        numerator, a8, a16 = section['numerator'], section['a8'], section['a16']
        y = []
        for n in range(len(x)):
            acc = sum(tap * x[n - k] for k, tap in enumerate(numerator) if n >= k)
            if n >= 8:
                acc -= a8 * y[n - 8]
            if n >= 16:
                acc -= a16 * y[n - 16]
            y.append(max(-STATE_LIMIT, min(STATE_LIMIT - 1, (acc + 32768) >> 16)))
        x = y
    return [max(-2048, min(2047, (value + 2048) >> STATE_FRACTION_BITS)) for value in x]


def stimulus():
    """Gateware's seeded synthetic raw stream: eight channels of accepted samples."""
    rng = random.Random(20261016)
    samples = [[] for _ in range(RECORD_CHANNELS)]
    for n in range(STIMULUS_BEATS * SAMPLES_PER_BEAT):
        for ch in range(RECORD_CHANNELS):
            if ch >= TRIGGER_CHANNELS:
                value = (n * 17 + ch * 271) % 4096 - 2048
            elif n < 128:
                value = 0
            elif n == 128 + ch * 4:
                value = 2047 if ch % 2 == 0 else -2048
            elif n < 512:
                value = 0
            elif n < 1536:
                value = 850 - ch * 350
            elif n < 4096:
                value = math.floor(400 * math.sin(2 * math.pi * (.05 + .03 * ch) * n)
                                   + 210 * math.sin(2 * math.pi * .15 * n) + .5)
            elif n < 8192:
                value = rng.randrange(-2048, 2048)
            else:
                value = 0
            samples[ch].append(value)
    return samples


def write_reference(path, raw):
    """One line per accepted beat: 32 raw codes (ch0..7 x s0..3), 16 filtered codes."""
    filtered = [filter_samples(raw[ch]) for ch in range(TRIGGER_CHANNELS)]
    beats = len(raw[0]) // SAMPLES_PER_BEAT
    with Path(path).open('w') as stream:
        for beat in range(beats):
            span = range(beat * SAMPLES_PER_BEAT, (beat + 1) * SAMPLES_PER_BEAT)
            values = [raw[ch][n] for ch in range(RECORD_CHANNELS) for n in span]
            values += [filtered[ch][n] for ch in range(TRIGGER_CHANNELS) for n in span]
            stream.write(' '.join(map(str, values)) + '\n')
    return filtered


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('output', type=Path, help='GHDL reference file to write')
    args = parser.parse_args()
    write_reference(args.output, stimulus())
    print(f'Trigger Filter reference: {STIMULUS_BEATS} beats -> {args.output}')


if __name__ == '__main__':
    main()
