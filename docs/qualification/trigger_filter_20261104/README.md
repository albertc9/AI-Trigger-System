# Trigger Filter and raw event readout

Starting point: AI-Trigger-System v4.2.1 (`05dde72`, same tree as `main`
`5d4db66`). Final source: `9916771` on `v4.3`; `e450cb3` afterwards changes only
the value pinned by one Python test. Commits use the existing Albert identity.
No gateware integration or board test is part of this qualification.

The block now owns the high-pass filter that gateware applied in front of it:

- `TRIGGER_FILTER` high-passes channels 0-3 at the core input. Hi-Lo,
  continuous AI and Hi-Lo-gated AI all decide on the filtered samples.
- The ring stores the raw eight-channel beats plus a filtered plane for
  channels 0-3. Gated AI reads the filtered plane; event output reads only the
  raw beats, so the host receives the unfiltered input.
- The filter is a bit-exact VHDL port of gateware `adc_frontend_hpf` numerics
  (`e20c459`): two eight-sample look-ahead biquads, Q16 coefficients, 27-bit Q12
  state, 12-bit saturated output, state advanced only by `DATA_STR` beats.
  Latency is 17 `CLK_ADC` cycles; the raw beats, `DATA_STR`, `FORCE_TRIGGER` and
  `TRIGGER_MODE` are delayed by the same amount, so the core behaves as before,
  shifted by 17 cycles.
- The fixed CNN input baseline is removed. The CNN input gains are the values
  fitted behind this filter on the board: 4,837,986 / 4,972,914 / 4,869,568 /
  4,791,486 ppm.
- `TRIGGER_FILTER_ENABLE` (default `true`) selects a bit-preserving bypass with
  the same latency, used for simulation fixtures that already include the filter.
- Vivado flows default to the board part `xcku5p-ffvb676-3-e`.

Decision record: `notes/adr/0051`; ADR-0026 is amended and ADR-0047/0048 are
partially superseded.

## Local qualification (Mac)

At `e450cb3`, clean tree: 44/44 GHDL benches and 127/127 Python checks pass,
with no skips; the first-fixture check read a copy of the server reference.
`tb_trigger_filter` compares the RTL with `scripts/trigger_filter_reference.py`
on 4096 beats of the seeded gateware stimulus, with invalid-beat gaps, with 0
codes of tolerance, and checks the bypass, the 17-cycle latency and reset with
data in flight. `tb_multimode_trigger_filter` gives the raw and filtered planes
different data and shows that Hi-Lo and gated AI use the filtered plane while
events carry the raw beats. Eight fault injections were caught; see
`local_summary.json`.

`gateware_crosscheck.json` compares the reference with gateware `7a4b81d`
(filter source `e20c459`): stimulus and Q16 coefficients are identical, the
integer filter output is identical on all 16,384 samples of channels 0-3, and
the floating-point oracle differs by at most one ADC code.

## Server qualification (Vivado 2023.2)

All 67 resolved sources matched the Mac before any run. The server checkouts
only rewrote `Bender.lock` to their local dependency paths (diffs in
`orchestration/`). The native reference was rebuilt with Vitis HLS 2023.2
headers; its data hashes differ from v4.2 because the gains changed.

All eleven real-XPM system cases pass. The nine existing cases run with the
filter bypassed and match the regenerated reference exactly:

| Case | v4.2 events | v4.3 events |
| --- | ---: | ---: |
| continuous | 324 | 320 |
| gaps (9 cycles, 1.3 ns phase) | 324 | 320 |
| threshold +32 | 143 | 142 |
| threshold -32 | 1056 | 1056 |
| threshold minimum | 1096 | 1096 |
| threshold maximum | 0 | 0 |
| overload, then reset and normal run | 2 + 324 | 2 + 320 |
| lane reset, five modes and runtime switch | pass | pass |

The count changes come from re-encoding the normalized fixtures with the new
gains (`server/reference_comparison.json`): 62.6% of the 1,122,304 CNN input
codes moved by at most 3 LSB, and 10 windows with scores within 0.13 of zero
crossed the threshold (7 down, 3 up); one window crossed 2.0.

The two new cases run with the filter enabled:

| Case | Stimulus | Result |
| --- | --- | --- |
| `filter` | 64 windows of the seeded raw stream, minimum threshold | 64 events; every score equals the native HLS reference of the integer-filtered stream, every event beat equals the raw input |
| `hilo-filter` | DC -300, a step to +200 (a raw Hi-Lo pair), then a one-sample spike to +600 | one event, anchored at beat 257 next to the spike; the step does not trigger; the event carries the raw beats |

`tb_ai_trigger_top.sv` (dataset flow) passes an `xvlog` syntax check.

Routed OOC, `xcku5p-ffvb676-3-e`, 250 MHz ADC / 200 MHz CNN, four threads:

| Build | WNS (ns) | WHS (ns) | CLB LUTs | Registers | BRAM / URAM / DSP |
| --- | ---: | ---: | ---: | ---: | --- |
| v4.2.1 `05dde72` | +0.211 | +0.005 | 75,462 | 52,010 | 25 / 6 / 64 |
| v4.3 `9916771` | +0.091 | +0.003 | 106,155 | 87,418 | 25 / 9 / 720 |

TNS and THS are zero and routing errors are zero in both builds; the OOC Vivado
logs have no ERROR or CRITICAL WARNING lines. `05dde72` has HDL, Bender files and OOC Tcl
identical to v4.2 `ef510cf`. The filter hierarchy uses 30,773 LUTs (671 SRL),
35,388 registers and 656 DSPs, with no block RAM or URAM; the filtered ring
plane adds 3 URAM. The v4.3 worst setup path is `EVENT_RECORDER` to
`GATED_CNN_READER` in `CLK_ADC`, outside the filter; the worst hold path is
CNN core FIFO LUTRAM in `CLK_CNN`, as in the baseline. CDC rows (all 261
endpoints safe) and methodology findings are identical to the baseline. The
added DRC advisories are DSP pipelining recommendations. The default-activity
power estimate rises from 3.70 W to 7.83 W (vectorless, heuristic).

Not covered: gateware integration at 260/195 MHz (removing gateware's
`adc_frontend_hpf`), board testing, and a physical or phase-equivalence claim
for the empirical filter fit.

Files: `local_summary.json`, `local_logs.tar.gz`, `gateware_crosscheck.json`
and `gateware_crosscheck.py`, and under `server/` the OOC reports and
orchestration logs, `ooc_summary.json`, `source_manifest.json`, the main and
filter `reference.json`, `reference_comparison.json`, `simulation_summary.json`
and the simulation logs. Server root:
`/home/work1/Works/ait-trigger-filter-20261104-9916771`.
