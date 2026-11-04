# Editing CNN input calibration

The CNN converts the Filtered Trigger Waveform of channels 0..3, the output of
`HDL/rtl/TRIGGER_FILTER.vhd`. The filter removes DC, so there is no fixed
baseline. Saved event waveforms, the raw ring plane and all eight raw ADC
channels stay unfiltered and unscaled. Hi-Lo decides on the filtered samples at
ADC scale. Continuous AI and gated AI use the same zero-cycle conversion.

Edit one file, then rebuild and qualify the bitstream:

- `HDL/rtl/CNN_INPUT_GAIN_PKG.vhd`: `CNN_INPUT_GAIN_PPM`, indexed explicitly
  by channel. `4_837_986` means gain 4.837986; `1_000_000` means unity.

The current gains, 4.837986 / 4.972914 / 4.869568 / 4.791486, were fitted on
the board on 2026-10-16 behind the same filter (40 complete events, gateware
`9fab7d7`). For each channel:

```
model_input = filtered_code * gain / 64
native_code = clamp(floor(model_input * 32 + 0.5), -511, +511)
```

For unity gain, set all gains to `1_000_000`. The lookup automatically expands
its address range if needed. There is no manually maintained ROM file or
saturation threshold to edit.

`CNN_INPUT_CALIBRATION_PKG.cnn_calibrate_adc(code, channel)` hides the current
constant lookup. `AI_TRIGGER_PKG.adc_to_axis16` is the thin native-slot adapter;
both input packers pass the channel explicitly. The gain function runs only
during constant elaboration, so it adds no arithmetic pipeline to the ADC
stream. A future clocked/runtime implementation must preserve stream valid,
lane selection and window metadata alignment and will need an explicit latency
contract at this seam.

`scripts/build_native_reference.py` reads the VHDL gains directly,
inverse-encodes normalized fixtures, and generates an independent HLS C++
quantization reference for all 4 x 4096 input codes. Its `filter/` bundle runs
a seeded raw stream through `scripts/trigger_filter_reference.py` before the CNN.
Regenerate references after every parameter change. Actual physical ADC
recordings retain their raw codes.

Run local GHDL and native reference/Verilator checks, then Vivado system
simulation, routed OOC and full-board timing before using a new bitstream.
Changing four constants does not preserve the prior routed timing result.
