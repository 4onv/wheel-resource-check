import json
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path

from wheel_resource_check import check_wheels, make_demo

SCRIPT = Path(__file__).resolve().parents[1] / 'wheel_resource_check.py'


class WheelResourceTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix='wheel resource ')
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.wheels, self.contract = make_demo(self.root)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, '-I', str(SCRIPT), *map(str, args)],
                              cwd=self.root, capture_output=True, text=True, encoding='utf-8')

    def test_reports_missing_resource_and_groups_byte_drift(self):
        report = check_wheels(self.wheels, self.contract)
        self.assertFalse(report['passed'])
        self.assertEqual(report['missing'], [{
            'wheel': self.wheels[1].name, 'paths': self.contract['required'],
        }])
        self.assertEqual(report['differences'][0]['path'], self.contract['identical'][0])
        self.assertCountEqual([g['wheels'] for g in report['differences'][0]['groups']],
                              [[wheel.name] for wheel in self.wheels])
        self.assertEqual(report, check_wheels(reversed(self.wheels), self.contract))

    def test_repaired_wheels_pass_and_single_wheel_can_check_presence(self):
        make_demo(self.root, repaired=True)
        self.assertTrue(check_wheels(self.wheels, self.contract)['passed'])
        self.assertTrue(check_wheels(self.wheels[:1], {'required': self.contract['required']})['passed'])

    def test_supports_epoch_and_local_version_in_artifact_names(self):
        wheels, contract = make_demo(self.root, repaired=True, version='2!1.0+linux.1')
        result = check_wheels(wheels, contract)
        self.assertTrue(result['passed'])
        self.assertEqual(result['version'], '2!1.0+linux.1')
        with self.assertRaisesRegex(ValueError, 'share a distribution'):
            check_wheels([self.wheels[0], wheels[1]], contract)

    def test_platlib_projects_to_installed_path_and_scripts_do_not(self):
        stem = 'example_catalog-1.0.data'
        with zipfile.ZipFile(self.wheels[0], 'a') as wheel:
            wheel.writestr(stem + '/platlib/example_catalog/extra.json', '{}')
            wheel.writestr(stem + '/scripts/example_catalog/extra.py', 'pass')
        info = check_wheels(self.wheels[:1], {'required': [
            'example_catalog/extra.json', 'example_catalog/extra.py',
        ]})
        self.assertEqual(info['missing'][0]['paths'], ['example_catalog/extra.py'])

    def test_rejects_conflicting_installed_paths(self):
        with zipfile.ZipFile(self.wheels[0], 'a') as wheel:
            wheel.writestr(self.contract['required'][0], 'collision')
        with self.assertRaisesRegex(ValueError, 'maps to installed path'):
            check_wheels(self.wheels, self.contract)

    def test_rejects_unsafe_path_names_and_duplicate_zip_members(self):
        with zipfile.ZipFile(self.wheels[0], 'a') as wheel:
            wheel.writestr('../outside', 'invalid name')
        with self.assertRaisesRegex(ValueError, 'invalid relative file path'):
            check_wheels(self.wheels, self.contract)
        make_demo(self.root)
        with zipfile.ZipFile(self.wheels[0], 'a') as wheel, warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            wheel.writestr('example_catalog/__init__.py', 'duplicate')
        with self.assertRaisesRegex(ValueError, 'duplicate ZIP entry'):
            check_wheels(self.wheels, self.contract)

    def test_symlinks_do_not_count_as_resources(self):
        link = zipfile.ZipInfo('example_catalog/link')
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        with zipfile.ZipFile(self.wheels[0], 'a') as wheel:
            wheel.writestr(link, 'example_catalog/data/catalog.json')
        with self.assertRaisesRegex(ValueError, 'not a regular file'):
            check_wheels(self.wheels, {'required': ['example_catalog/link']})

    def test_rejects_invalid_contracts_and_mixed_release_inputs(self):
        for invalid in ({}, {'required': './x'}, {'identical': ['../x']},
                        {'required': ['x', 'x']}, {'required': ['C:/x']}, {'unknown': []}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                check_wheels(self.wheels, invalid)
        with self.assertRaisesRegex(ValueError, 'at least two'):
            check_wheels(self.wheels[:1], self.contract)
        with self.assertRaisesRegex(ValueError, 'distinct'):
            check_wheels([self.wheels[0], self.wheels[0]], self.contract)
        different = self.root / self.wheels[1].name.replace('-1.0-', '-2.0-')
        shutil.copyfile(self.wheels[1], different)
        with self.assertRaisesRegex(ValueError, 'share a distribution'):
            check_wheels([self.wheels[0], different], self.contract)

    def test_rejects_invalid_zip_and_oversized_resource(self):
        original = self.wheels[0]
        with zipfile.ZipFile(original, 'a', compression=zipfile.ZIP_DEFLATED) as wheel:
            wheel.writestr('big.bin', b'0' * (16 * 1024 * 1024 + 1))
        with self.assertRaisesRegex(ValueError, 'exceed 16 MiB'):
            check_wheels([original], {'required': ['big.bin']})
        original.write_bytes(b'not a zip')
        with self.assertRaisesRegex(ValueError, 'not a zip file'):
            check_wheels([original], {'required': ['big.bin']})

    def test_cli_exit_codes_and_demo(self):
        config = self.root / 'contract.json'
        config.write_text(json.dumps(self.contract), encoding='utf-8')
        args = ['check', '--json', '--contract', config, *self.wheels]
        broken = self.run_cli(*args)
        self.assertEqual(broken.returncode, 1, broken.stderr)
        self.assertFalse(json.loads(broken.stdout)['passed'])
        make_demo(self.root, repaired=True)
        fixed = self.run_cli(*args)
        self.assertEqual(fixed.returncode, 0, fixed.stderr)
        self.assertTrue(json.loads(fixed.stdout)['passed'])
        config.write_bytes(b'[')
        self.assertEqual(self.run_cli(*args).returncode, 2)
        demo = self.run_cli('demo', '--json')
        self.assertEqual(demo.returncode, 0, demo.stderr)
        self.assertTrue(json.loads(demo.stdout)['synthetic'])


if __name__ == '__main__':
    unittest.main()
