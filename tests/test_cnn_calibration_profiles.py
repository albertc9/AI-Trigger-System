"""Changing only calibration constants changes the public packed CNN input."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class CalibrationProfilesTest(unittest.TestCase):
    def test_cnn_input_has_no_fixed_baseline(self):
        # The Trigger Filter removes DC, so the CNN ingress applies gain only.
        self.assertFalse((ROOT/'HDL/rtl/CNN_INPUT_OFFSET_PKG.vhd').exists())
        for path in ['Bender.yml', 'HDL/rtl/CNN_INPUT_CALIBRATION_PKG.vhd',
                     'scripts/build_native_reference.py', 'scripts/native_reference.cpp']:
            with self.subTest(path=path):
                self.assertNotRegex((ROOT/path).read_text(),
                                    r'CNN_INPUT_OFFSET|input_offset|BASELINE_(UV|CODES)|'
                                    r'calibration_baselines|cnn_input_baseline')

    def test_cnn_input_gains_are_fitted_behind_the_trigger_filter(self):
        # Board fit of 2026-10-16 behind the same filter (40 complete events).
        source = (ROOT/'HDL/rtl/CNN_INPUT_GAIN_PKG.vhd').read_text()
        block = re.search(r'CNN_INPUT_GAIN_PPM\s*:.*?:=\s*\((.*?)\);', source, re.S).group(1)
        gains = [int(v.replace('_', '')) for _, v in re.findall(r'(\d+)\s*=>\s*([\d_]+)', block)]
        self.assertEqual(gains, [4_837_986, 4_972_914, 4_869_568, 4_791_486])

    @unittest.skipUnless(shutil.which('ghdl') and shutil.which('bender'), 'requires local HDL tools')
    def test_calibration_can_be_removed_or_replaced_by_editing_only_constants(self):
        sources = subprocess.check_output(['bender', 'script', 'flist', '-t', 'rtl'], cwd=ROOT, text=True).splitlines()
        hilo = next(Path(p) for p in sources if Path(p).name.lower() == 'pre_trigger_pkg.vhd')
        # Hand-worked native codes for raw samples 0, 64, 128 across channels.
        profiles = [
            ([1_000_000]*4, [[0]*4, [32]*4, [64]*4]),
            ([2_000_000, 4_000_000, 6_000_000, 8_000_000],
             [[0, 0, 0, 0], [64, 128, 192, 256], [128, 256, 384, 511]]),
        ]
        for gains, expected in profiles:
            with self.subTest(gains=gains), tempfile.TemporaryDirectory() as folder:
                tmp = Path(folder)
                rtl = ROOT/'HDL/rtl'
                text = (rtl/'CNN_INPUT_GAIN_PKG.vhd').read_text()
                pattern = r'(constant\s+CNN_INPUT_GAIN_PPM\s*:.*?:=\s*\()(.*?)(\);)'
                entries = ', '.join(f'{ch} => {value}' for ch, value in enumerate(gains))
                (tmp/'CNN_INPUT_GAIN_PKG.vhd').write_text(re.sub(pattern, lambda m: m[1]+entries+m[3], text, flags=re.S))
                checks = []
                for sample, row in enumerate(expected):
                    for ch, code in enumerate(row):
                        lo = (sample*4+ch)*16
                        checks.append(f'assert signed(packed({lo+15} downto {lo})) = to_signed({code},16) severity failure;')
                (tmp/'tb_profile.vhd').write_text('''library ieee;
use ieee.std_logic_1164.all; use ieee.numeric_std.all; use std.env.all;
use work.AI_TRIGGER_PKG.all;
entity tb_profile is end; architecture test of tb_profile is begin process
variable adc : adc_data4_t := (others => (others => (others => '0')));
variable packed : std_logic_vector(LANE_FIFO_WRITE_WIDTH-1 downto 0);
begin
for ch in 0 to 3 loop for sample in 0 to 2 loop
adc(ch)(sample) := std_logic_vector(to_signed(sample*64,12));
end loop; end loop;
packed := pack_cnn_batch(adc);
'''+ '\n'.join(checks)+'''\nstop; wait; end process; end;
''')
                files = [hilo, tmp/'CNN_INPUT_GAIN_PKG.vhd',
                         rtl/'CNN_INPUT_CALIBRATION_PKG.vhd', rtl/'AI_TRIGGER_PKG.vhd', tmp/'tb_profile.vhd']
                for command in [['ghdl', '-a', '--std=08', *map(str, files)],
                                ['ghdl', '-e', '--std=08', 'tb_profile'],
                                ['ghdl', '-r', '--std=08', 'tb_profile', '--assert-level=error']]:
                    result = subprocess.run(command, cwd=tmp, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stdout+result.stderr)


if __name__ == '__main__':
    unittest.main()
