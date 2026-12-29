"""The public native simulation CLI must reject incomplete vendor runs."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class NativeSimulationCliTest(unittest.TestCase):
    def test_threshold_preserves_the_complete_signed_external_word(self):
        for threshold, encoded in [(-33, 'ffffffdf'), (-2147483648, '80000000'),
                                   (2147483647, '7fffffff')]:
            with self.subTest(threshold=threshold), tempfile.TemporaryDirectory() as folder:
                tmp = Path(folder)
                reference = tmp/'reference'
                reference.mkdir()
                (reference/'reference.json').write_text(json.dumps({'windows':16,'files':{}}))
                vendor = tmp/'vivado'
                vendor.write_text('#!/usr/bin/env python3\n'
                                  'from pathlib import Path\nimport sys\n'
                                  'out=Path(sys.argv[sys.argv.index("-log")+1]).parent\n'
                                  'log=out/"project/sim/simulate.log"\n'
                                  'log.parent.mkdir(parents=True)\n'
                                  f'expected="THRESHOLD={encoded}"\n'
                                  'log.write_text("PASS native system windows=16" if expected in '
                                  '(out/"run.tcl").read_text() else "Fatal: corrupted threshold")\n')
                vendor.chmod(0o755)
                result = subprocess.run([sys.executable,str(ROOT/'scripts/run_native_sim.py'),
                                         '--reference',str(reference),'--output',str(tmp/'result'),
                                         '--threshold',str(threshold),'--vivado',str(vendor)],
                                        cwd=ROOT,capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stderr)

    def test_trigger_filter_case_enables_the_filter_and_uses_its_reference(self):
        for testbench, suffix in [('tb_native_system', '/filter'), ('tb_native_modes', '')]:
            with self.subTest(testbench=testbench), tempfile.TemporaryDirectory() as folder:
                tmp = Path(folder)
                reference = tmp/'reference'
                (reference/'filter').mkdir(parents=True)
                for bundle in (reference, reference/'filter'):
                    (bundle/'reference.json').write_text(json.dumps({'windows':64,'files':{}}))
                vendor = tmp/'vivado'
                marker = {'tb_native_system':'PASS native system windows=64',
                          'tb_native_modes':'PASS native modes complete'}[testbench]
                vendor.write_text('#!/usr/bin/env python3\n'
                                  'from pathlib import Path\nimport sys\n'
                                  'out=Path(sys.argv[sys.argv.index("-log")+1]).parent\n'
                                  'log=out/"project/sim/simulate.log"\n'
                                  'log.parent.mkdir(parents=True)\n'
                                  'tcl=(out/"run.tcl").read_text()\n'
                                  f'ok="TRIGGER_FILTER_ENABLE=1" in tcl and "REFERENCE={reference.resolve()}{suffix} " in tcl\n'
                                  f'log.write_text("{marker}" if ok else "Fatal: wrong filter setup")\n')
                vendor.chmod(0o755)
                result = subprocess.run([sys.executable,str(ROOT/'scripts/run_native_sim.py'),
                                         '--reference',str(reference),'--output',str(tmp/'result'),
                                         '--testbench',testbench,'--trigger-filter','--vivado',str(vendor)],
                                        cwd=ROOT,capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stderr)

    def test_default_cases_keep_the_trigger_filter_bypassed(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            reference = tmp/'reference'
            reference.mkdir()
            (reference/'reference.json').write_text(json.dumps({'windows':16,'files':{}}))
            vendor = tmp/'vivado'
            vendor.write_text('#!/usr/bin/env python3\n'
                              'from pathlib import Path\nimport sys\n'
                              'out=Path(sys.argv[sys.argv.index("-log")+1]).parent\n'
                              'log=out/"project/sim/simulate.log"\n'
                              'log.parent.mkdir(parents=True)\n'
                              'tcl=(out/"run.tcl").read_text()\n'
                              'log.write_text("Fatal: filter enabled" if "TRIGGER_FILTER_ENABLE" in tcl '
                              'else "PASS native system windows=16")\n')
            vendor.chmod(0o755)
            result = subprocess.run([sys.executable,str(ROOT/'scripts/run_native_sim.py'),
                                     '--reference',str(reference),'--output',str(tmp/'result'),
                                     '--vivado',str(vendor)],
                                    cwd=ROOT,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_qualification_adds_the_two_trigger_filter_cases(self):
        spec = importlib.util.spec_from_file_location(
            'run_native_qualification', ROOT/'scripts/run_native_qualification.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.CASES['filter'], ['--trigger-filter','--threshold','-2147483648'])
        self.assertEqual(module.CASES['hilo-filter'], ['--testbench','tb_native_modes','--trigger-filter'])

    def test_partial_mode_passes_are_not_a_completed_regression(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            reference = tmp/'reference'
            reference.mkdir()
            (reference/'reference.json').write_text(json.dumps({'windows':16,'files':{}}))
            vendor = tmp/'vivado'
            vendor.write_text('#!/usr/bin/env python3\n'
                              'from pathlib import Path\nimport sys\n'
                              'out=Path(sys.argv[sys.argv.index("-log")+1]).parent\n'
                              'log=out/"project/sim/simulate.log"\n'
                              'log.parent.mkdir(parents=True)\n'
                              'log.write_text("PASS native mode=0 events=2 CNN=0\\nSimulator terminated early\\n")\n')
            vendor.chmod(0o755)
            result = subprocess.run([sys.executable,str(ROOT/'scripts/run_native_sim.py'),
                                     '--reference',str(reference),'--output',str(tmp/'result'),
                                     '--testbench','tb_native_modes','--vivado',str(vendor)],
                                    cwd=ROOT,capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0,'partial success must not qualify all trigger modes')
            self.assertIn('FAIL native simulation',result.stderr)


if __name__ == '__main__':
    unittest.main()
