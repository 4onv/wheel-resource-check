"""Compare the audit with resources visible through a real offline pip install."""

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

from wheel_resource_check import check_wheels, make_demo

probe = """
import hashlib, importlib.resources, pathlib, sys
sys.path.insert(0, sys.argv[1])
root = importlib.resources.files('example_catalog')
skill = root.joinpath('skills', 'demo', 'SKILL.md')
catalog = root.joinpath('data', 'catalog.json')
print(int(skill.is_file()), hashlib.sha256(catalog.read_bytes()).hexdigest())
"""

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    wheels, contract = make_demo(root, version='2!1.0+local.1')
    report = check_wheels(wheels, contract)
    missing = {row['wheel'] for row in report['missing']}
    hashes = {name: group['sha256'] for group in report['differences'][0]['groups']
              for name in group['wheels']}
    for index, wheel in enumerate(wheels):
        target = root / f'install-{index}'
        subprocess.run([sys.executable, '-m', 'pip', '--isolated', 'install', '--disable-pip-version-check',
                        '--no-index', '--no-deps', '--no-compile', '--target', str(target), str(wheel)],
                       cwd=root, check=True)
        found, digest = subprocess.check_output(
            [sys.executable, '-I', '-c', probe, str(target)], cwd=root, text=True,
        ).split()
        assert (found == '0') == (wheel.name in missing), wheel.name
        assert digest == hashes[wheel.name], wheel.name

print('Offline installed resources and byte hashes match the wheel audit.')
