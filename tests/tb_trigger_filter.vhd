-- =============================================================================
-- tb_trigger_filter
-- TRIGGER_FILTER against the integer reference (scripts/trigger_filter_reference.py).
-- Built-in vectors run by default; REFERENCE_FILE adds the 4096-beat stream.
-- Two instances share the stimulus: filter enabled and bit-preserving bypass.
-- =============================================================================

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;
use std.textio.all;
use work.AI_TRIGGER_PKG.all;

entity tb_trigger_filter is
    generic (REFERENCE_FILE : string := "");
end entity;

architecture test of tb_trigger_filter is
    constant CLK_PERIOD : time := 4 ns;
    constant LATENCY : natural := 17;
    constant BUILTIN_BEATS : natural := 32;
    constant REPLAY_BEATS : natural := 4;

    type first_samples_t is array (0 to N_TRIGGER_CH - 1, 0 to 15) of integer;
    type last_beat_t is array (0 to N_TRIGGER_CH - 1, 0 to N_BATCH_S - 1) of integer;
    -- Reference outputs for the built-in stream (first four beats, last beat):
    -- ch0 +2047 impulse, ch1 -2048 impulse at beat 1 sample 2, ch2 DC 700,
    -- ch3 alternating +-300.
    constant FIRST_SAMPLES : first_samples_t := (
        (1509, -905, -516, -239, -37, 93, 155, 156, 114, 49, -16, -67, -93, -93, -73, -40),
        (0, 0, 0, 0, 0, 0, -1510, 905, 517, 239, 37, -93, -155, -156, -114, -49),
        (516, 207, 30, -52, -64, -32, 20, 74, 113, 130, 124, 101, 70, 38, 13, -1),
        (221, -354, 278, -313, 308, -294, 317, -294, 310, -303, 301, -311, 297, -311, 300, -306));
    constant LAST_BEAT : last_beat_t := (
        (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0), (304, -304, 304, -304));

    type adc_pipe_t is array (0 to LATENCY - 1) of adc_data4_t;

    signal clk : std_logic := '0';
    signal rst : std_logic := '1';
    signal data_str : std_logic := '0';
    signal adc : adc_data4_t := (others => (others => (others => '0')));
    signal replay : boolean := false;
    signal finished : boolean := false;
    signal checked_beats : natural := 0;

    signal on_str, off_str : std_logic;
    signal on_raw, on_trigger, off_raw, off_trigger : adc_data4_t;
    signal delayed_str : std_logic_vector(0 to LATENCY - 1) := (others => '0');
    signal delayed_adc : adc_pipe_t;

    function builtin_sample(ch : natural; n : natural) return integer is
    begin
        case ch is
            when 0 => if n = 0 then return 2047; else return 0; end if;
            when 1 => if n = 6 then return -2048; else return 0; end if;
            when 2 => return 700;
            when 3 => if n mod 2 = 0 then return 300; else return -300; end if;
            when others => return (n * 37 + ch * 101) mod 4096 - 2048;
        end case;
    end function;

    function code(value : std_logic_vector) return integer is
    begin
        return to_integer(signed(value));
    end function;
begin
    clk <= not clk after CLK_PERIOD / 2 when not finished else '0';

    u_FILTER : entity work.TRIGGER_FILTER
        generic map (ENABLE => true)
        port map (
            CLK => clk, RST => rst, DATA_STR => data_str, ADC_DATA4 => adc,
            DATA_STR_OUT => on_str, RAW_DATA4 => on_raw, TRIGGER_DATA4 => on_trigger);

    u_BYPASS : entity work.TRIGGER_FILTER
        generic map (ENABLE => false)
        port map (
            CLK => clk, RST => rst, DATA_STR => data_str, ADC_DATA4 => adc,
            DATA_STR_OUT => off_str, RAW_DATA4 => off_raw, TRIGGER_DATA4 => off_trigger);

    -- Independent latency model: the input beat and strobe delayed 17 cycles.
    delay_model : process (clk)
    begin
        if rising_edge(clk) then
            delayed_adc <= adc & delayed_adc(0 to LATENCY - 2);
            if rst = '1' then
                delayed_str <= (others => '0');
            else
                delayed_str <= data_str & delayed_str(0 to LATENCY - 2);
            end if;
        end if;
    end process;

    stimulus : process
        file stream : text;
        variable row : line;
        variable value : integer;
        variable beats : natural;

        procedure send_beat(beat : natural) is
        begin
            data_str <= '1';
            wait until rising_edge(clk);
            data_str <= '0';
            -- Invalid-beat bubbles: one cycle every 5th beat, nine every 37th.
            if beat mod 37 = 36 then
                for i in 1 to 9 loop wait until rising_edge(clk); end loop;
            elsif beat mod 5 = 4 then
                wait until rising_edge(clk);
            end if;
        end procedure;

        procedure send_builtin(count : natural) is
        begin
            for beat in 0 to count - 1 loop
                for ch in 0 to N_ADC_CH - 1 loop
                    for s in 0 to N_BATCH_S - 1 loop
                        adc(ch)(s) <= std_logic_vector(to_signed(
                            builtin_sample(ch, beat * N_BATCH_S + s), 12));
                    end loop;
                end loop;
                send_beat(beat);
            end loop;
        end procedure;

        procedure drain is
        begin
            for i in 1 to LATENCY + 4 loop wait until rising_edge(clk); end loop;
        end procedure;
    begin
        for i in 1 to 4 loop wait until rising_edge(clk); end loop;
        rst <= '0';
        if REFERENCE_FILE = "" then
            beats := BUILTIN_BEATS;
            send_builtin(beats);
        else
            beats := 0;
            file_open(stream, REFERENCE_FILE, read_mode);
            while not endfile(stream) loop
                readline(stream, row);
                for ch in 0 to N_ADC_CH - 1 loop
                    for s in 0 to N_BATCH_S - 1 loop
                        read(row, value);
                        adc(ch)(s) <= std_logic_vector(to_signed(value, 12));
                    end loop;
                end loop;
                send_beat(beats);
                beats := beats + 1;
            end loop;
            file_close(stream);
        end if;
        drain;
        assert checked_beats = beats report "filter output lost or added beats" severity failure;

        -- Reset with data in flight, then replay: filter state must restart cold.
        replay <= true;
        send_builtin(2);
        rst <= '1';
        data_str <= '1';
        for i in 1 to 3 loop wait until rising_edge(clk); end loop;
        data_str <= '0';
        rst <= '0';
        for i in 1 to LATENCY + 2 loop
            wait until rising_edge(clk);
            assert on_str = '0' and off_str = '0'
                report "beats in flight must not survive reset" severity failure;
        end loop;
        send_builtin(REPLAY_BEATS);
        drain;
        assert checked_beats = REPLAY_BEATS
            report "replay after reset lost or added beats" severity failure;

        report "PASS trigger filter " & integer'image(beats) & " beats, bypass and reset";
        finished <= true;
        stop;
        wait;
    end process;

    checker : process (clk)
        file expected_stream : text;
        variable opened : boolean := false;
        variable row : line;
        variable value : integer;
        variable expected : integer;
        variable beat : natural := 0;
        variable expected_row : last_beat_t;
    begin
        if rising_edge(clk) then
            if rst = '1' then
                beat := 0;
                checked_beats <= 0;
            else
                assert on_str = delayed_str(LATENCY - 1) and off_str = delayed_str(LATENCY - 1)
                    report "filter latency must be 17 cycles" severity failure;
                if on_str = '1' then
                    assert on_raw = delayed_adc(LATENCY - 1) and off_raw = delayed_adc(LATENCY - 1)
                        report "raw channels must pass through unchanged" severity failure;
                    assert off_trigger = off_raw
                        report "bypass must preserve every bit" severity failure;
                    for ch in N_TRIGGER_CH to N_ADC_CH - 1 loop
                        assert on_trigger(ch) = on_raw(ch)
                            report "record-only channels must not be filtered" severity failure;
                    end loop;

                    if REFERENCE_FILE /= "" and not replay then
                        if not opened then
                            file_open(expected_stream, REFERENCE_FILE, read_mode);
                            opened := true;
                        end if;
                        readline(expected_stream, row);
                        for i in 1 to N_ADC_CH * N_BATCH_S loop read(row, value); end loop;
                        for ch in 0 to N_TRIGGER_CH - 1 loop
                            for s in 0 to N_BATCH_S - 1 loop
                                read(row, expected_row(ch, s));
                            end loop;
                        end loop;
                        for ch in 0 to N_TRIGGER_CH - 1 loop
                            for s in 0 to N_BATCH_S - 1 loop
                                assert code(on_trigger(ch)(s)) = expected_row(ch, s)
                                    report "filtered code mismatch beat=" & integer'image(beat) &
                                           " ch=" & integer'image(ch) & " s=" & integer'image(s)
                                    severity failure;
                            end loop;
                        end loop;
                    elsif beat < 4 or (beat = BUILTIN_BEATS - 1 and not replay) then
                        for ch in 0 to N_TRIGGER_CH - 1 loop
                            for s in 0 to N_BATCH_S - 1 loop
                                if beat < 4 then
                                    expected := FIRST_SAMPLES(ch, beat * N_BATCH_S + s);
                                else
                                    expected := LAST_BEAT(ch, s);
                                end if;
                                assert code(on_trigger(ch)(s)) = expected
                                    report "filtered code mismatch beat=" & integer'image(beat) &
                                           " ch=" & integer'image(ch) & " s=" & integer'image(s)
                                    severity failure;
                            end loop;
                        end loop;
                    end if;
                    beat := beat + 1;
                    checked_beats <= beat;
                end if;
            end if;
        end if;
    end process;
end architecture;
