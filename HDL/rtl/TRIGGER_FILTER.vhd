-- =============================================================================
-- TRIGGER_FILTER
-- High-pass Trigger Filter for Trigger Channels 0..3, ahead of every trigger
-- mode.  Bit-exact port of the gateware adc_frontend_hpf numerics (gateware
-- e20c459): two fitted biquads, each in eight-sample look-ahead form, so at
-- four samples per beat the feedback reaches back two and four accepted
-- beats.  Q16 coefficients, signed 27-bit Q12 state, 52-bit sums, rounding
-- with ties toward +infinity and saturation, 12-bit output.  The state only
-- advances on DATA_STR beats; reset clears it.  Every output has a fixed
-- 17-cycle latency, and the raw beat and DATA_STR are delayed to match.
-- ENABLE = false is a bit-preserving bypass with the same latency.
-- Reference model: scripts/trigger_filter_reference.py.
-- =============================================================================

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.AI_TRIGGER_PKG.all;

entity TRIGGER_FILTER is
    generic (
        ENABLE : boolean := true
    );
    port (
        CLK           : in  std_logic;
        RST           : in  std_logic;
        DATA_STR      : in  std_logic;
        ADC_DATA4     : in  adc_data4_t;

        DATA_STR_OUT  : out std_logic;
        RAW_DATA4     : out adc_data4_t;   -- all channels, delayed, unchanged
        TRIGGER_DATA4 : out adc_data4_t    -- channels 0..3 filtered, 4..7 raw
    );
end entity TRIGGER_FILTER;

architecture rtl of TRIGGER_FILTER is
    constant LATENCY       : positive := TRIGGER_FILTER_LATENCY;
    constant N_SECTIONS    : positive := 2;
    constant TAPS          : positive := 17;
    constant PRODUCT_SLOTS : positive := 32;  -- adder tree width; slots 17..31 are zero
    constant HISTORY       : positive := 16;  -- previous samples kept per section

    subtype state_t is signed(26 downto 0);
    subtype acc_t is signed(51 downto 0);

    type tap_row_t is array (0 to TAPS - 1) of integer;
    type tap_table_t is array (0 to N_SECTIONS - 1) of tap_row_t;
    type section_int_t is array (0 to N_SECTIONS - 1) of integer;
    constant NUMERATOR_Q16 : tap_table_t := (
        (48308, -10635, -11314, -9156, -5261, -914, 2753, 5008, 28336,
         -264, -2399, -3522, -3573, -2762, -1460, -78, 8645),
        (65536, -24868, -12550, -6529, -3575, -2117, -1388, -1015, -44468,
         15860, 7726, 3764, 1835, 895, 437, 214, 243));
    constant A8_Q16  : section_int_t := (30839, -43651);
    constant A16_Q16 : section_int_t := (10321, 138);

    type state_array_t is array (natural range <>) of state_t;
    type acc_array_t is array (natural range <>) of acc_t;
    subtype state_beat_t is state_array_t(0 to N_BATCH_S - 1);
    type stage_beat_t is array (0 to N_SECTIONS) of state_beat_t;  -- 0 = filter input
    type channel_stage_t is array (0 to N_TRIGGER_CH - 1) of stage_beat_t;
    type channel_valid_t is array (0 to N_TRIGGER_CH - 1) of std_logic_vector(0 to N_SECTIONS);
    type adc_pipe_t is array (0 to LATENCY - 1) of adc_data4_t;

    constant ZERO_STATE_BEAT : state_beat_t := (others => (others => '0'));
    constant ZERO_ADC_DATA4  : adc_data4_t := (others => (others => (others => '0')));

    signal stage_data  : channel_stage_t := (others => (others => ZERO_STATE_BEAT));
    signal stage_valid : channel_valid_t := (others => (others => '0'));
    signal filtered    : adc_data4_t := ZERO_ADC_DATA4;
    signal str_pipe    : std_logic_vector(0 to LATENCY - 1) := (others => '0');
    signal adc_pipe    : adc_pipe_t := (others => ZERO_ADC_DATA4);

    function state_round(value : acc_t) return state_t is
        variable rounded : acc_t;
    begin
        rounded := shift_right(value + 32768, 16);
        if rounded > 2**26 - 1 then
            return to_signed(2**26 - 1, state_t'length);
        elsif rounded < -(2**26) then
            return to_signed(-(2**26), state_t'length);
        end if;
        return resize(rounded, state_t'length);
    end function;

    function adc_round(value : state_t) return adc_sample_t is
        variable rounded : signed(27 downto 0);
    begin
        rounded := shift_right(resize(value, 28) + 2048, 12);
        if rounded > 2047 then
            return std_logic_vector(to_signed(2047, 12));
        elsif rounded < -2048 then
            return std_logic_vector(to_signed(-2048, 12));
        end if;
        return std_logic_vector(resize(rounded, 12));
    end function;
begin
    gen_filter : if ENABLE generate
        gen_channel : for ch in 0 to N_TRIGGER_CH - 1 generate
            gen_input : for s in 0 to N_BATCH_S - 1 generate
                stage_data(ch)(0)(s) <= shift_left(resize(signed(ADC_DATA4(ch)(s)), state_t'length), 12);
            end generate;
            stage_valid(ch)(0) <= DATA_STR;

            gen_section : for sec in 0 to N_SECTIONS - 1 generate
                subtype acc_slots_t is acc_array_t(0 to PRODUCT_SLOTS - 1);
                subtype acc16_t is acc_array_t(0 to 15);
                subtype acc8_t is acc_array_t(0 to 7);
                subtype acc4_t is acc_array_t(0 to 3);
                subtype acc2_t is acc_array_t(0 to 1);
                type products_t is array (0 to N_BATCH_S - 1) of acc_slots_t;
                type sums1_t is array (0 to N_BATCH_S - 1) of acc16_t;
                type sums2_t is array (0 to N_BATCH_S - 1) of acc8_t;
                type sums3_t is array (0 to N_BATCH_S - 1) of acc4_t;
                type sums4_t is array (0 to N_BATCH_S - 1) of acc2_t;
                type history_y_t is array (0 to 3) of state_beat_t;

                signal history_x      : state_array_t(0 to HISTORY - 1) := (others => (others => '0'));
                signal history_y      : history_y_t := (others => ZERO_STATE_BEAT);
                signal products       : products_t := (others => (others => (others => '0')));
                signal sums1          : sums1_t := (others => (others => (others => '0')));
                signal sums2          : sums2_t := (others => (others => (others => '0')));
                signal sums3          : sums3_t := (others => (others => (others => '0')));
                signal sums4          : sums4_t := (others => (others => (others => '0')));
                signal sums5          : acc4_t := (others => (others => '0'));
                signal feedforward    : acc4_t := (others => (others => '0'));
                signal feedback8      : acc4_t := (others => (others => '0'));
                signal feedback16     : acc4_t := (others => (others => '0'));
                signal fir_valid      : std_logic_vector(0 to 5) := (others => '0');
                signal feedback_valid : std_logic := '0';

                attribute use_dsp : string;
                attribute use_dsp of products : signal is "yes";
                attribute use_dsp of feedback8 : signal is "yes";
                attribute use_dsp of feedback16 : signal is "yes";
            begin
                -- Fully pipelined feedforward polynomial.  Invalid beats may flow
                -- here but never enter the recursive state, so no reset is needed.
                feedforward_path : process (CLK)
                    variable window : state_array_t(0 to N_BATCH_S + HISTORY - 1);
                begin
                    if rising_edge(CLK) then
                        -- Newest first: the current beat (sample 3..0), then history.
                        for i in 0 to N_BATCH_S - 1 loop
                            window(i) := stage_data(ch)(sec)(N_BATCH_S - 1 - i);
                        end loop;
                        for i in 0 to HISTORY - 1 loop
                            window(N_BATCH_S + i) := history_x(i);
                        end loop;
                        for s in 0 to N_BATCH_S - 1 loop
                            for t in 0 to PRODUCT_SLOTS - 1 loop
                                if t < TAPS then
                                    products(s)(t) <= resize(window(N_BATCH_S - 1 - s + t) *
                                        to_signed(NUMERATOR_Q16(sec)(t), 18), acc_t'length);
                                else
                                    products(s)(t) <= (others => '0');
                                end if;
                            end loop;
                            for t in 0 to 15 loop
                                sums1(s)(t) <= products(s)(2 * t) + products(s)(2 * t + 1);
                            end loop;
                            for t in 0 to 7 loop
                                sums2(s)(t) <= sums1(s)(2 * t) + sums1(s)(2 * t + 1);
                            end loop;
                            for t in 0 to 3 loop
                                sums3(s)(t) <= sums2(s)(2 * t) + sums2(s)(2 * t + 1);
                            end loop;
                            for t in 0 to 1 loop
                                sums4(s)(t) <= sums3(s)(2 * t) + sums3(s)(2 * t + 1);
                            end loop;
                            sums5(s) <= sums4(s)(0) + sums4(s)(1);
                        end loop;
                    end if;
                end process;

                -- Registered feedback at distances of two and four accepted beats.
                recursive_path : process (CLK)
                    variable next_y : state_t;
                begin
                    if rising_edge(CLK) then
                        if RST = '1' then
                            fir_valid <= (others => '0');
                            feedback_valid <= '0';
                            stage_valid(ch)(sec + 1) <= '0';
                            history_x <= (others => (others => '0'));
                            history_y <= (others => ZERO_STATE_BEAT);
                            stage_data(ch)(sec + 1) <= ZERO_STATE_BEAT;
                        else
                            fir_valid <= stage_valid(ch)(sec) & fir_valid(0 to 4);
                            feedback_valid <= fir_valid(5);
                            stage_valid(ch)(sec + 1) <= feedback_valid;
                            if stage_valid(ch)(sec) = '1' then
                                for i in HISTORY - 1 downto N_BATCH_S loop
                                    history_x(i) <= history_x(i - N_BATCH_S);
                                end loop;
                                for s in 0 to N_BATCH_S - 1 loop
                                    history_x(s) <= stage_data(ch)(sec)(N_BATCH_S - 1 - s);
                                end loop;
                            end if;
                            for s in 0 to N_BATCH_S - 1 loop
                                -- With the previous beat's result in flight, history
                                -- entry 0 is beat k-2; after a bubble it is k-1.
                                if feedback_valid = '1' then
                                    feedback8(s) <= resize(history_y(0)(s) *
                                        to_signed(A8_Q16(sec), 18), acc_t'length);
                                    feedback16(s) <= resize(history_y(2)(s) *
                                        to_signed(A16_Q16(sec), 18), acc_t'length);
                                else
                                    feedback8(s) <= resize(history_y(1)(s) *
                                        to_signed(A8_Q16(sec), 18), acc_t'length);
                                    feedback16(s) <= resize(history_y(3)(s) *
                                        to_signed(A16_Q16(sec), 18), acc_t'length);
                                end if;
                                feedforward(s) <= sums5(s);
                                if feedback_valid = '1' then
                                    next_y := state_round(feedforward(s) - feedback8(s) - feedback16(s));
                                    stage_data(ch)(sec + 1)(s) <= next_y;
                                    history_y(0)(s) <= next_y;
                                    for j in 1 to 3 loop
                                        history_y(j)(s) <= history_y(j - 1)(s);
                                    end loop;
                                end if;
                            end loop;
                        end if;
                    end if;
                end process;
            end generate;

            output_stage : process (CLK)
            begin
                if rising_edge(CLK) then
                    if RST = '1' then
                        filtered(ch) <= (others => (others => '0'));
                    elsif stage_valid(ch)(N_SECTIONS) = '1' then
                        for s in 0 to N_BATCH_S - 1 loop
                            filtered(ch)(s) <= adc_round(stage_data(ch)(N_SECTIONS)(s));
                        end loop;
                    end if;
                end if;
            end process;
        end generate;
    end generate;

    delay_line : process (CLK)
    begin
        if rising_edge(CLK) then
            adc_pipe <= ADC_DATA4 & adc_pipe(0 to LATENCY - 2);
            if RST = '1' then
                str_pipe <= (others => '0');
            else
                str_pipe <= DATA_STR & str_pipe(0 to LATENCY - 2);
            end if;
        end if;
    end process;

    DATA_STR_OUT <= str_pipe(LATENCY - 1);
    RAW_DATA4 <= adc_pipe(LATENCY - 1);

    gen_trigger_out : for ch in 0 to N_ADC_CH - 1 generate
        gen_filtered : if ENABLE and ch < N_TRIGGER_CH generate
            TRIGGER_DATA4(ch) <= filtered(ch);
        end generate;
        gen_raw : if not ENABLE or ch >= N_TRIGGER_CH generate
            TRIGGER_DATA4(ch) <= adc_pipe(LATENCY - 1)(ch);
        end generate;
    end generate;
end architecture rtl;
