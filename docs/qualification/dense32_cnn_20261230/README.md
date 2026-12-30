# Depthwise Dense-32 CNN core

Starting point: AI-Trigger-System v4.3.0 (`fbdbbf7`). Qualified RTL: `d89d7b0`
on `v4.4`, with CNN-Core-Generator `f3dc62d` (5.0.0) and the RTL of
CNN-Core-Wrapper `ad39dfc` (7.0.0). Later commits change one simulation
threshold, one pinned test value, documents and the Bender version pins.
Gateware integration, a full-board build and a board test are not part of this
qualification.

What changed:

- The CNN is `k7s2_depthwise_dense32_narrow` (29,137 parameters), converted with
  RAVEL 1.9.0 for the unchanged trigger input type `ap_fixed<10,5>`. The Trigger
  Filter, the CNN input gains and the two-lane structure are unchanged.
- The native score is `ap_fixed<12,8>`: signed bits 11:0, unit 1/16. It was
  `ap_fixed<21,11>`, unit 1/1024. `CNN_SCORE_WIDTH` and `CNN_SCORE_FRAC_BITS` in
  `AI_TRIGGER_PKG.vhd` own this format, and the scripts read it from there.
- `CNN_THRESH` keeps its external format (signed 32-bit, unit 1/16), but the
  scores of the two models are not comparable, so old threshold values must not
  be reused. The 1 Hz noise threshold supplied with this model is 8.9375, word
  143 (`0x8F`).

## Local qualification (Mac)

At `5c48f68`: 44/44 GHDL benches and 127/127 Python checks pass, with no skips;
the first-fixture check read a copy of the server reference. See
`local_summary.json`.

Cross-check at threshold 8.9375 on the 1,000 supplied windows (500 signal, 500
noise). It compares implementations and does not measure model quality:

| Scores | Signal accepted | Noise accepted | Decisions that differ from the packaged scores |
| --- | ---: | ---: | ---: |
| Packaged with the model | 87/500 | 0/500 | - |
| HLS reference, windows applied directly | 87/500 | 0/500 | 2/1000 |
| HLS reference, through 12-bit ADC codes and gains | 88/500 | 0/500 | 1/1000 |

## Server qualification (Vivado 2023.2)

All 99 resolved sources matched the Mac before any run. The server checkout only
rewrote `Bender.lock` to its local dependency paths (diff in `orchestration/`).
The native reference was rebuilt with Vitis HLS 2023.2 headers: 96 built-in
windows plus the 1,000 supplied windows.

All eleven real-XPM system cases pass, with exact scores and complete raw events:

| Case | v4.3 events | v4.4 events |
| --- | ---: | ---: |
| continuous | 320 | 268 |
| gaps (9 cycles, 1.3 ns phase) | 320 | 268 |
| threshold +32 (2.0) | 142 | 175 |
| threshold -32 (-2.0) | 1056 | 1096 |
| threshold minimum | 1096 | 1096 |
| threshold maximum | 0 | 0 |
| overload, then reset and normal run | 2 + 320 | 2 + 268 |
| filter | 64 | 64 |
| hilo-filter | 1, anchor 257 | 1, anchor 257 |
| lane reset, five modes and runtime switch | pass | pass |

The counts differ because the model differs. No reference score of the new model
is below -17/16, so the cut at -2.0 accepts every window and no longer tests a
negative threshold. The case was therefore run again at -16 (-1.0): 746 events,
the number predicted by the reference, with 297 windows exactly at the threshold
and correctly rejected. `5c48f68` makes -16 the setting of `threshold-negative`.

Routed OOC, `xcku5p-ffvb676-3-e`, four threads. The second build uses the gateware
clocks; only the two clock periods in its constraint file differ:

| Build | WNS (ns) | WNS ADC / CNN (ns) | WHS (ns) | CLB LUTs | Registers | BRAM / URAM / DSP |
| --- | ---: | --- | ---: | ---: | ---: | --- |
| v4.3 `9916771`, 250/200 MHz | +0.091 | +0.091 / +0.263 | +0.003 | 106,155 | 87,418 | 25 / 9 / 720 |
| v4.4 `d89d7b0`, 250/200 MHz | +0.245 | +0.245 / +0.396 | +0.017 | 94,995 | 100,495 | 69 / 9 / 948 |
| v4.4 `d89d7b0`, 260/195 MHz | +0.165 | +0.165 / +0.663 | +0.003 | 94,985 | 100,090 | 69 / 9 / 948 |

TNS and THS are zero, there are no routing errors, and the Vivado logs have no
ERROR or CRITICAL WARNING lines. At 250/200 MHz the block uses 43.8% of the LUTs,
23.2% of the registers, 14.4% of the block RAM, 14.1% of the URAM and 52.0% of the
DSPs of the device. One CNN core uses about 29,300 LUTs, 22 block RAM tiles and
146 DSPs. The worst setup path is again `EVENT_RECORDER` to `GATED_CNN_READER` in
`CLK_ADC`, outside the CNN. The CDC rows are identical to v4.3.

Methodology has one finding that v4.3 did not have, the advisory `CLKC-53`: Vivado
placed the two synchronous lane resets on global buffers that share one driver.
They carry resets, not clocks, and their paths are timed. The added DRC warnings
are DSP pipelining recommendations. The default-activity power estimate is 7.60 W
against 7.83 W (vectorless, heuristic).

Not covered: gateware integration at 260/195 MHz, board testing, the trigger rate
on measured detector noise, and the score threshold behind the real analog chain.

Files: `local_summary.json`, `local_logs.tar.gz`, and under `server/` the OOC
reports and orchestration logs, `ooc_summary.json`, `source_manifest.json`, the
main and filter `reference.json`, `simulation_summary.json` and the simulation
logs. Server root: `/home/work1/Works/ait-v44-20261230`.
