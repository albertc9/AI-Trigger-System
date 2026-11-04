-- Static CNN-only gain configuration. Edit these four values, then rebuild.
-- One million means unity gain; no stream/control code needs to change.
-- Fitted on the board behind the Trigger Filter (2026-10-16, 40 events).
library ieee;
use ieee.std_logic_1164.all;

package CNN_INPUT_GAIN_PKG is
    type cnn_gain_ppm_array_t is array (0 to 3) of positive;
    constant CNN_INPUT_GAIN_PPM : cnn_gain_ppm_array_t := (
        0 => 4_837_986,
        1 => 4_972_914,
        2 => 4_869_568,
        3 => 4_791_486
    );
    -- Elaboration-only arithmetic, folded into the calibration lookup.
    function cnn_apply_input_gain(value : real; channel : natural) return real;
end package;

package body CNN_INPUT_GAIN_PKG is
    function cnn_apply_input_gain(value : real; channel : natural) return real is
    begin
        return value * real(CNN_INPUT_GAIN_PPM(channel)) / 1_000_000.0;
    end function;
end package body;
