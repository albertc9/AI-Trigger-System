# AI-Trigger-System

[![License: Apache-2.0 WITH SHL-2.1](https://img.shields.io/badge/license-Apache--2.0%20WITH%20SHL--2.1-green)](LICENSE)

Runtime-selectable FPGA trigger and event readout for continuous radio-detector
ADC data. The DAQ input and event output run at 250 MHz with four samples per
cycle, giving 1 Gsps per channel.

Channels 0-3 feed the trigger algorithms. Every accepted event records channels
0-7. One bitstream supports housekeeping, AI, Hi-Lo, and Hi-Lo-gated AI modes.

## Architecture

![Trigger and event readout architecture](pic/trigger_system_architecture.png)

Editable source: [`pic/trigger_system_architecture.drawio`](pic/trigger_system_architecture.drawio)
and [`trigger_system_architecture.drawio.pdf`](pic/trigger_system_architecture.drawio.pdf).

The raw eight-channel stream always advances one shared 64-chunk waveform ring.
A high-pass Trigger Filter on channels 0-3 feeds every trigger mode; the ring
also keeps those filtered channels for gated AI, and events always carry the raw
input beats. Only the active trigger path creates work. The event recorder, output FIFO, ring,
two CNN lanes, and Hi-Lo engine are shared across modes.

```text
AI_TRIGGER_TOP
  AI_TRIGGER_CORE
    TRIGGER_FILTER                 high-pass channels 0-3, matched raw delay
    ADC_CHUNK_DISTRIBUTOR          continuous AI input
    CNN_CORE_LANE x 2              shared CNN inference lanes
    CNN_RESULT_ARBITER
    MULTIMODE_EVENT_PATH
      TRIGGER_MODE_CTRL            safe runtime switching
      HOUSEKEEPING_TRIGGER_CTRL    Capture-All and External
      HILO_INPUT_ADAPTER
      HILO_TRIGGER_CTRL            Bender-managed PRE_TRIGGER wrapper
      GATED_CNN_READER             centered ring window to a free CNN lane
      WAVEFORM_RING_BUFFER         64 chunks, eight raw + four filtered channels
      RING_READ_ARBITER
      EVENT_RECORDER
      EVENT_OUTPUT_FIFO
      EVENT_RATE_MONITOR           windowed count of emitted events
```

### Trigger modes

| `TRIGGER_MODE` | Mode | Event rule |
| --- | --- | --- |
| `0000` | Capture-All | Every complete 256-sample chunk becomes an event. |
| `0001` | External | A rearmed `FORCE_TRIGGER` rising edge selects one centered event. |
| `0010` | AI | Every chunk is evaluated by the CNN; `score > CNN_THRESH` triggers. |
| `0011` | Hi-Lo | A Hi-Lo decision selects one centered event. |
| `0100` | Hi-Lo + AI | Hi-Lo selects a centered ring window; the shared CNN makes the final decision. |

Values `0101` through `1111` fail closed. After reset the active mode is
`1111`; the first valid request applies after the first complete ADC chunk.

A runtime change stops new work at a chunk boundary and waits for the current
CNN, CDC, recorder, and output state to drain. The latest requested mode wins;
intermediate requests are not queued.

### Clocks and event timing

| Clock | Rate | Use |
| --- | ---: | --- |
| `CLK_ADC` | 250 MHz | ADC ingest, ring, Hi-Lo, event recorder, output |
| `CLK_CNN` | 200 MHz | CNN input streams and inference |

`RST` asserts high. It is synchronized locally on release in both clock
domains.

`EVENT_TIMESTAMP[23:0]` counts accepted 256-sample chunks. One tick is 64 ADC
beats. `EVENT_TRIGGER_OFFSET[5:0]` identifies the anchor beat inside the chunk.
The absolute anchor beat is:

```text
EVENT_TIMESTAMP * 64 + EVENT_TRIGGER_OFFSET
```

Capture-All and continuous AI use offset zero. External and Hi-Lo modes retain
their accepted trigger anchor.

## Interfaces

Bit ranges below use `[MSB:LSB]` notation.

### ADC input

`ADC_DATA[383:0]` carries eight channels, four signed 12-bit samples per channel:

```text
ADC_DATA[(ch * 4 + sample) * 12 +: 12] = ADC_DATA4(ch)(sample)
```

`DATA_STR` is the beat-valid signal. There is no ADC backpressure port; every
beat with `DATA_STR=1` is accepted.

`ADC_DATA` must be the raw, unfiltered ADC stream. `TRIGGER_FILTER` high-passes
channels 0-3 for every trigger mode: Hi-Lo, continuous AI and gated AI all decide
on the filtered samples, while the event path keeps the original 12-bit samples.
It is a bit-exact port of the gateware `adc_frontend_hpf` numerics (gateware
`e20c459`), advances only on `DATA_STR` beats, and adds a fixed 17-cycle
`CLK_ADC` latency; the raw beats, `DATA_STR`, `FORCE_TRIGGER` and `TRIGGER_MODE`
are delayed by the same amount. The `TRIGGER_FILTER_ENABLE` generic (default `true`) selects a
bit-preserving bypass with the same latency, used only for simulation fixtures
that already include the filter.

The CNN converts the filtered channels with per-channel gains fitted behind the
filter (`CNN_INPUT_GAIN_PKG.vhd`), at model scale `filtered*gain/64`, without a
fixed baseline. Conversion to native `ap_fixed<10,5,AP_RND,AP_SAT_SYM>` is
`q = clamp(round(filtered*gain/2), -511, 511)`, sign-extended into each 16-bit
slot. Two chronological ADC writes form a 512-bit native beat. See
[CNNInputCalibration.md](docs/CNNInputCalibration.md). The gains are
compile-time constants, not an online configuration port. See the block-level
[trigger filter qualification](docs/qualification/trigger_filter_20261104/README.md).

### Configuration

| Input | Meaning |
| --- | --- |
| `TRIGGER_MODE[3:0]` | Requested runtime mode |
| `FORCE_TRIGGER` | External housekeeping trigger pulse |
| `CNN_THRESH[31:0]` | Stable signed 32-bit threshold word, unit 1/16 (step 0.0625) |
| `HL_THRESH[11:0]` | Non-negative Hi-Lo threshold in ADC codes of the filtered trigger channels |
| `HILO_WINDOW[7:0]` | Hi-Lo high/low window, 0–255 accepted samples |
| `COINC_WINDOW[7:0]` | Cross-channel coincidence window, 0–255 accepted samples |
| `BIN_THR[3:0]` | Required channel multiplicity, valid range 1-4 |

CNN scores retain native `ap_fixed<12,8>`; the external threshold format is
independent of the IP:

```text
score_float = signed(score[11:0]) / 16
threshold_float = signed(CNN_THRESH[31:0]) / 16
CNN_THRESH_raw = threshold_float * 16
```

Configuration is sampled with the work item so one inference uses one stable
threshold. Hi-Lo configuration is latched at safe Hi-Lo mode entry.
Both window inputs are now 8 bits and are no longer silently clamped to 16/32.
The canonical Hi-Lo core still consumes 16 samples, assembled from four accepted
ADC beats; aggregate order, fourth-beat anchor, result latency and the 256-sample
event size are unchanged. Strobe gaps do not consume window samples. The existing
AI wrapper configuration checks and blanking/busy/loss policy remain unchanged;
in particular, AI still rejects `BIN_THR=0`, while the standalone dependency's
original `BIN_THR=0` behavior is preserved.
The comparison remains strictly greater than, with full-width handling of
negative and out-of-native-range thresholds. See
[CNNThresholdInterface.md](docs/CNNThresholdInterface.md) for the fixed contract
and migration examples; threshold 2.0 is now the external word 32.

### Event output

The event output is a `CLK_ADC` ready/valid stream. Each event is exactly 64
beats and contains 256 samples from channels 0-7.

```text
EVENT_DATA[(ch * 4 + sample) * 12 +: 12] = raw 12-bit sample
```

`EVENT_TIMESTAMP` and `EVENT_TRIGGER_OFFSET` remain stable for all 64 beats.
`EVENT_LAST` is high on the final beat. The output FIFO holds two complete
events and only starts a new event when one full-event credit is available.

Status outputs report the active mode, pending mode switch, invalid mode,
Hi-Lo rate blanking, invalid Hi-Lo configuration, and sticky event loss.

### Event rate

`EVENT_RATE_COUNT[15:0]` is the number of emitted events (final beat
transferred) in the last `EVENT_RATE_WINDOW_SEC[6:0]` seconds, so the rate is
`EVENT_RATE_COUNT / EVENT_RATE_WINDOW_SEC` Hz. One second is 3,906,250 accepted
chunks of ADC data (exact at 1 GSa/s); the window holds the last 64 completed
seconds and the outputs update once per second. Each second saturates at 1023
events; `EVENT_RATE_HIGH` marks a window containing such a second, in which case
the count is a lower bound. Reset and every active-mode change restart the
window from 0 seconds. The `AI_TRIGGER_TOP` generic `EVENT_RATE_BIN_CHUNKS`
shortens the second for simulation only. See
[Deliverables.md](docs/Deliverables.md#event-rate) and the block-level
[event rate qualification](docs/qualification/event_rate_20261103/README.md).

## Source layout

| Path | Contents |
| --- | --- |
| `HDL/rtl/` | OOC top, multimode control, ring/event path, CDC, CNN lanes |
| `HDL/sim/` | Mixed-language full-system simulation wrapper and testbench |
| `HDL/constraints/` | OOC timing and CDC constraints |
| `scripts/` | Vivado launchers, analyzers, report and waveform tools |
| `tests/` | GHDL and Python regression tests |
| `docs/` | DAQ delivery interface and implementation notes |
| `build/multimode_trigger_validation/` | Tracked multimode validation report and raw artifacts |
| `build/vivado_ooc_ai_trigger/` | Tracked OOC checkpoints and Vivado reports |

Main integration files:

| File | Role |
| --- | --- |
| `HDL/rtl/AI_TRIGGER_TOP.vhd` | DAQ-facing OOC boundary |
| `HDL/rtl/AI_TRIGGER_CORE.vhd` | CNN cluster and multimode integration |
| `HDL/rtl/TRIGGER_FILTER.vhd` | High-pass Trigger Filter for channels 0-3 |
| `HDL/rtl/MULTIMODE_EVENT_PATH.vhd` | Shared mode, ring, trigger, and event path |
| `HDL/rtl/TRIGGER_MODE_CTRL.vhd` | Safe runtime mode switching |
| `HDL/rtl/HILO_TRIGGER_CTRL.vhd` | Hi-Lo wrapper, rate protection, request generation |
| `HDL/rtl/GATED_CNN_READER.vhd` | Hi-Lo-centered waveform replay into CNN |
| `HDL/rtl/WAVEFORM_RING_BUFFER.vhd` | Shared eight-channel history |
| `HDL/rtl/EVENT_RECORDER.vhd` | Complete-event ring readout |
| `HDL/rtl/EVENT_RATE_MONITOR.vhd` | Windowed event rate |
| `HDL/rtl/CNN_CORE_LANE.vhd` | Per-lane CDC and CNN stream control |

## Dependencies

`Bender.yml` requires CNN-Core-Wrapper 7.x, which pulls in CNN-Core-Generator
5.x, and Hi-Lo Trigger v3.0.0 (`047d14a25ca0df95d2219eded90e0b449574ae15`).
`Bender.lock` pins the exact revisions. Each of the two lanes sends 32 native 512-bit beats per window; the
wrapper passes native control and scores through unchanged. The system owns
ADC conversion, FIFO width conversion, work metadata, and scheduling.

```bash
cargo install bender
bender checkout
```

Vivado launchers regenerate their source list from the Bender graph. Do not add
a parallel manual source list.
The Hi-Lo upgrade uses the exact semantic-version requirement `=3.0.0` and the
scoped `bender update hilo-trigger --fetch`; it does not update CNN dependencies.

A normal checkout resolves the exact Git pins without local overrides. If using
`Bender.local` during development, verify the resolved source hashes; an override
can change compiled code independently of the published pins.

## Native CNN validation

The current CNN is the depthwise Dense-32 model of CNN-Core-Generator 5.0.0. All
eleven real-XPM system cases pass, and routed OOC meets timing at 250/200 MHz (WNS
+0.245 ns) and at the gateware clocks of 260/195 MHz (WNS +0.165 ns). See the
[Dense-32 qualification](docs/qualification/dense32_cnn_20261230/README.md) for the
evidence and its limits. The model's 1 Hz noise threshold is 8.9375
(`CNN_THRESH = 0x8F`); threshold values of earlier models do not carry over.

Normalized fixtures are encoded as `round(X*64/gain[ch])` with the per-channel
gains and run with the Trigger Filter bypassed, because they already include the
filter; a seeded raw stream from `scripts/trigger_filter_reference.py` covers the
filter itself. Physical-voltage CSVs retain their original ADC scale. See the
[fixed 4.4 gain qualification](docs/qualification/fixed_cnn_gain_x4p4_20261014/README.md)
for the earlier common-gain encoding.

See the [fixed x6 gain validation](docs/qualification/fixed_cnn_gain_x6_20261004/README.md)
for the v3.6 change and its validation limits. Normalized model fixtures are
encoded as `round(X*64/6)` before gain; physical-voltage CSVs retain their
original ADC scale. CNN Core Generator data and model weights are unchanged.
All nine actual-IP/XPM cases pass. Routed OOC meets ADC/CNN 250/200 MHz with
setup WNS +0.415/+0.250 ns and overall hold WHS +0.004 ns. DRC has zero errors
and CDC has zero unsafe or unknown endpoints. This is block-level validation.

The [Hi-Lo v3 integration qualification](docs/qualification/hilo_v3_20260919/README.md)
is the pre-gain two-lane implementation baseline, with its source audit and reproduction commands.
The [stable threshold qualification](docs/qualification/stable_cnn_threshold_20260918/README.md)
is the pre-upgrade comparison baseline.
The earlier integration results remain in [NativeCNNQualification.md](docs/NativeCNNQualification.md).

For that pre-gain baseline, all nine actual-IP scenarios pass, including 1096 exact-score windows and 475
complete eight-channel events at threshold zero, plus positive, negative and
extreme external thresholds. Routed OOC meets 250/200 MHz with ADC/CNN setup
WNS +0.311/+0.180 ns and overall WHS +0.007 ns, zero DRC errors and zero unsafe
or unknown CDC endpoints. Relative to the pre-upgrade baseline, LUT/FF grow
by 0.269%/0.090%, with no added DSP/BRAM/URAM. The accepted minimum setup margin
is 0.0 ns. This is block-level qualification, not gateware or board validation.

## Historical validation (previous CNN)

The following plots, scores, and counts are retained for historical comparison;
they do not describe the native CNN.

The complete report, raw CSVs, XSim logs, centered waveform arrays, and machine
summaries are in
[`build/multimode_trigger_validation/REPORT.md`](build/multimode_trigger_validation/REPORT.md).

### Five-mode simulation

All modes used the same 1000-chunk dataset with 180 signal labels. CNN threshold
was zero. The baseline Hi-Lo configuration used raw threshold 192,
`HILO_WINDOW=5`, `COINC_WINDOW=32`, and `BIN_THR=2`.

| Mode | Events | CNN evaluations | TP / FP | Accuracy | Recall | Result |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `0000` | 1000 | 0 | - | - | - | Exact Capture-All contract |
| `0001` | 250 | 0 | - | - | - | Exact interval-4 external contract |
| `0010` | 162 | 1000 | 162 / 0 | 98.2% | 90.0% | No overflow, drop, or event loss |
| `0011` | 24 | 0 | 19 / 5 | 83.4% | 10.6% | Rate blanking and event loss observed |
| `0100` | 0 | 24 | 0 / 0 | 82.0% | 0% | All gated CNN scores were below zero |

Recall is `TP / (TP + FN)`. The 82% result in mode `0100` is only the
all-background baseline from 820 negative labels.

The mode-`0010` score stream was also compared with the Bender-locked standalone
CNN wrapper. All 1000 rows matched exactly in sample ID, raw score bits, decoded
score, and prediction. The 18 false negatives are not a multimode alignment
error.

### Hi-Lo thresholds and gated CNN windows

The reference analysis uses background `RMS = std(X_test[label=0]) = 1.020686`.
One RMS is 65.3239 raw ADC codes, so raw 192 is 2.939 RMS. The requested 3.4 and
4 RMS points use raw 222 and 261.

| Hi-Lo threshold | Mode `0011` events | Mode `0100` CNN runs | Mode `0100` events | Blanking |
| --- | ---: | ---: | ---: | ---: |
| 2.939 RMS / raw 192 | 24 | 24 | 0 | Yes |
| 3.398 RMS / raw 222 | 11 | 11 | 0 | Yes |
| 3.995 RMS / raw 261 | 19 | 19 | 0 | No |

The non-monotonic final event count is caused by rate blanking and busy-path
loss. The independent Hi-Lo candidate count remains monotonic: 133, 51, and 20.

The following plot shows the 24 raw-192 windows sent to the gated CNN. Samples
are converted exactly like the RTL and normalized by background RMS. The gray
band is the 16-sample Hi-Lo decision group; the dashed line is the centered
boundary.

![Hi-Lo-centered CNN inputs](build/multimode_trigger_validation/threshold_192/plot/hilo_gated_centered_waveforms.png)

Plots for 3.4 and 4 RMS are included in the full report.

### Historical OOC implementation (superseded CNN)

The figures below describe the previous five-lane system, not native two-lane
qualification. Current evidence is recorded in
[fixed x6 gain validation](docs/qualification/fixed_cnn_gain_x6_20261004/README.md).

The Wrapper v5.0.0 and CNN Core v4.1.0 OOC run closes timing at
`CLK_ADC=250 MHz` and `CLK_CNN=200 MHz` with no routing errors.

| Metric | Result |
| --- | ---: |
| WNS / TNS | 0.039 ns / 0 ns |
| WHS / THS | 0.029 ns / 0 ns |
| CLB LUTs | 37,207 (17.15%) |
| CLB registers | 33,406 (7.70%) |
| BRAM tiles | 33.5 (6.98%) |
| URAM | 6 (9.38%) |
| DSP | 200 (10.96%) |
| Vectorless power | 2.315 W (medium confidence) |

The tracked
[`build/vivado_ooc_ai_trigger/reports/`](build/vivado_ooc_ai_trigger/reports/)
directory contains the timing, utilization, CDC, methodology, and power output
from this implementation run.

## Build and test

Run local regressions:

```bash
python3 -m unittest discover -s tests
python3 scripts/run_ghdl_tests.py
```

Build the ADC-aware reference and run the actual-IP/XPM suite using the commands
in [NativeCNNQualification.md](docs/NativeCNNQualification.md). Once the reference
exists, the complete suite is:

```bash
python3 scripts/run_native_qualification.py \
  --reference build/native_reference \
  --output build/native_qualification \
  --vivado /tools/Xilinx/Vivado/2023.2/bin/vivado
```

The older `run_vivado_sim.py`, dataset sweeps and pulse plots remain useful for
historical experiments; their default test-data directories are not the new
native qualification corpus.

Run OOC synthesis and implementation:

```bash
python3 scripts/run_vivado_build.py \
  --vivado /tools/Xilinx/Vivado/2023.2/bin/vivado \
  --bender /home/work1/.cargo/bin/bender \
  --impl
```

The OOC flow uses Bender for source order, applies
`HDL/constraints/ai_trigger_ooc.xdc`, and does not map the wide DAQ ports to
package pins.

Run the focused NSF continuous-readout check:

```bash
python3 scripts/run_nsf_jul_27_sim.py
```

Generate or analyze DAQ bring-up pulse sweeps:

```bash
scripts/run_bringup_pulse_sweeps.sh
python3 scripts/plot_bringup_scores.py --out-dir build/bringup_sim
```

Scan the eight tracked offset-corrected oscilloscope records through the current
native two-lane AI Trigger system:

```bash
scripts/run_real_noise_scan.sh
```

By default the input is taken from `data/Amp_Scope_Data_3_Offsetted`; the launcher
does not depend on a Downloads path. Each 1000-sample, 1 GSa/s record is scanned
with all 745 complete 256-sample windows at one-sample stride. The measured
waveform drives trigger channel 0 and the other raw ADC channels remain zero.
The windows are streamed back-to-back through trigger mode `0010` using the
current `AI_TRIGGER_TOP_TB_WRAP` interface and the Bender-locked native CNN.

`CNN_THRESH` uses the current signed 32-bit external format with unit `1/16`.
For example, run with a threshold of `1.0` using:

```bash
REAL_NOISE_CNN_THRESH_RAW=16 scripts/run_real_noise_scan.sh
```

Use `REAL_NOISE_PREPARE_ONLY=1` to generate manifests and test vectors without
Vivado, or `REAL_NOISE_ANALYZE_ONLY=1` to rebuild summaries and plots from an
existing completed scan. Final results are written under
`build/real_noise_scan`, including `offset_scan_summary.csv`, per-record score
CSVs and plots, each original 1000-sample input waveform, an eight-panel input
overview, combined offset overlays, and `scan_provenance.json` with the AI
Trigger commit, dependency revisions, and dataset hashes. Generated
`testhex_stream` files remain ignored.

Scan the four single-channel neutrino examples with fixed CNN ingress gain six
and native threshold word 45 (`2.8125`):

```bash
python3 scripts/run_real_noise_scan.py --dataset templates --isolated \
  --cnn-thresh-raw 45 --threshold-scan \
  --out-dir build/template_sliding_scan \
  --vivado /tools/Xilinx/Vivado/2023.2/bin/vivado
```

The physical CSV amplitude is preserved. Each saved native score is compared
with the supplied `_scores.csv`; the threshold sweep reuses those scores with
the hardware's strict `>` comparison. Complete-stream scans in modes 2, 3 and 4
reuse an isolated compiled XSim snapshot, with a fresh reset per scenario:

```bash
python3 scripts/run_template_stream_scan.py --phase-scan --hilo-scan \
  --snapshot-dir build/template_sliding_scan/nu_3m_2sigma_ev1_noisy/vendor/project/ai_trigger_scan.sim/sim_1/behav/xsim \
  --reference-engine build/native_reference/native_reference \
  --workers 4 --out-dir build/template_stream_scan
```

The reference executable must have its `weights/` directory and `reference.json`
beside it. The stream scan checks captured raw events and uses that independent
HLS reference for continuous chunks and centered gated windows. Its output
directory must be empty. Use `--prepare-only` to inspect inputs and the plan;
use `--case`, `--variants` and `--limit` for a smaller run. Select raw Hi-Lo
settings with `--hl-threshold-raw` and `--hilo-window`; `--gated-phase-scan`
scans its 16 aggregate phases without repeating 256 continuous-AI phases.
The four examples
support waveform characterization, not population efficiency or noise-rate
claims. Results and measurement limits are recorded in
[the template scan report](docs/qualification/template_scan_x6_20261004/README.md).

### Post-route SAIF power

Generate an activity-based OOC power estimate for the production
`AI_TRIGGER_TOP` boundary with:

```bash
python3 scripts/run_post_impl_saif.py \
  --vivado /tools/Xilinx/Vivado/2023.2/bin/vivado \
  --bender /home/work1/.cargo/bin/bender
```

The default run builds a fresh routed production checkpoint, then drives
30 acquisition chunks from the supplied CNN verification NPZ through continuous
AI mode. It selects reference windows 96 through 125 because the ADC-aware
reference prepends 96 built-in Vitis cross-check windows. The default is a
post-route functional simulation without SDF; this keeps the run focused on
switching activity rather than timing annotation.

Before Vivado starts, the launcher verifies the NPZ, `reference.json`,
`adc.hex`, and `all_expected.hex` hashes. The production-port testbench checks
the expected event decisions and complete raw event waveforms, and rejects any
reported event loss. A zero Vivado exit without the XSim PASS marker, SAIF, or
power/timing/utilization reports is still treated as a failure.

Outputs are written under `build/vivado_post_impl_saif_30chunks`. The raw SAIF
is intentionally ignored because of its size; the reports, XSim log, generated
launcher and hashed `run_manifest.json` are suitable for qualification
packaging after a successful run.

The qualified 30-chunk run measured 1.972 W total on-chip power: 1.510 W
dynamic and 0.463 W device static, with 173,782 of 174,661 design nets matched
and Vivado confidence `High`. See the
[30-chunk routed SAIF qualification](docs/qualification/saif_30chunks_20260926/README.md)
for the complete scope, timing result, warnings, provenance, and retained
reports.

## Delivery

DAQ-facing port definitions and basic test guidance are in
[`docs/Deliverables.md`](docs/Deliverables.md). Generate a compact delivery
archive with:

```bash
python3 scripts/package_delivery.py --version stable-threshold
```

`dist/` is generated output and is not committed.
