"""One-time comparison of the AI-Trigger filter reference with gateware's own HPF references."""
from pathlib import Path
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile

ait, gateware, output = map(Path, sys.argv[1:4])
hpf = gateware / 'tests/adc_frontend_hpf'
spec = importlib.util.spec_from_file_location('trigger_filter_reference', ait / 'scripts/trigger_filter_reference.py')
reference = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reference)

commit = subprocess.check_output(['git', '-C', str(gateware), 'rev-parse', 'HEAD'], text=True).strip()
hpf_commit = subprocess.check_output(['git', '-C', str(gateware), 'log', '-1', '--format=%H', '--',
                                      'sources/adc_frontend_hpf.sv'], text=True).strip()
metadata = json.loads(subprocess.check_output([sys.executable, '-B', str(hpf / 'derive_lookahead.py')], cwd=hpf))


def recurrence(values):
    # Verbatim logic of gateware tests/adc_frontend_hpf/make_cnn_reference.py.
    x = [v * 4096 for v in values]
    for section in metadata['sections']:
        y = []
        for n in range(len(x)):
            acc = sum(tap * x[n - k] for k, tap in enumerate(section['numerator_q16']) if n >= k)
            if n >= 8:
                acc -= section['a8_q16'] * y[n - 8]
            if n >= 16:
                acc -= section['a16_q16'] * y[n - 16]
            y.append(max(-(1 << 26), min((1 << 26) - 1, (acc + 32768) >> 16)))
        x = y
    return [max(-2048, min(2047, (value + 2048) >> 12)) for value in x]


def lanes(path):
    channels = [[] for _ in range(8)]
    for line in path.read_text().split():
        word = int(line, 16)
        for ch in range(8):
            for s in range(4):
                code = (word >> (ch * 64 + s * 16 + 4)) & 4095
                channels[ch].append(code if code < 2048 else code - 4096)
    return channels


with tempfile.TemporaryDirectory() as folder:
    fixtures = Path(folder)
    subprocess.run([sys.executable, '-B', str(hpf / 'make_reference.py'), str(fixtures)], check=True,
                   stdout=subprocess.DEVNULL)
    gw_input, gw_expected = lanes(fixtures / 'input.hex'), lanes(fixtures / 'expected.hex')
    hashes = {name: hashlib.sha256((fixtures / name).read_bytes()).hexdigest()
              for name in ('input.hex', 'expected.hex')}

ours = [reference.filter_samples(gw_input[ch]) for ch in range(4)]
sections = tuple(dict(numerator=tuple(s['numerator_q16']), a8=s['a8_q16'], a16=s['a16_q16'])
                 for s in metadata['sections'])
result = {
    'gateware_commit': commit,
    'gateware_hpf_source_commit': hpf_commit,
    'gateware_fixture_sha256': hashes,
    'samples_per_channel': len(gw_input[0]),
    'stimulus_identical': gw_input == reference.stimulus(),
    'coefficients_identical': sections == reference.SECTIONS,
    'integer_filter_identical_ch0_3': all(ours[ch] == recurrence(gw_input[ch]) for ch in range(4)),
    'max_code_error_vs_float_expected_ch0_3': max(abs(a - b) for ch in range(4)
                                                  for a, b in zip(ours[ch], gw_expected[ch][:len(ours[ch])])),
    'record_channels_pass_through': all(gw_expected[ch] == gw_input[ch] for ch in range(4, 8)),
}
output.write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result, indent=2))
ok = (result['stimulus_identical'] and result['coefficients_identical'] and
      result['integer_filter_identical_ch0_3'] and result['max_code_error_vs_float_expected_ch0_3'] <= 1)
sys.exit(0 if ok else 1)
