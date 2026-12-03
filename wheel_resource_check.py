#!/usr/bin/env python3
"""Verify declared resource files across a group of Python wheels."""

import argparse
import hashlib
import json
import re
import stat
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

MAX_WHEELS = 32
MAX_RULES = 256
MAX_ARCHIVE = 512 * 1024 * 1024
MAX_MEMBER = 16 * 1024 * 1024
MAX_RESOURCE_TOTAL = 64 * 1024 * 1024


def checked_path(name):
    if (not isinstance(name, str) or not name or len(name) > 1024
            or any(c in name for c in '\\:\x00') or not name.isprintable()
            or any(part in ('', '.', '..') for part in name.split('/'))):
        raise ValueError(f'invalid relative file path {name!r}')
    return name


def wheel_identity(path):
    fields = path.stem.split('-')
    if (path.suffix != '.whl' or len(fields) not in (5, 6)
            or not re.fullmatch(r'(?:[0-9]+!)?[A-Za-z0-9_.]+(?:\+[A-Za-z0-9]+(?:\.[A-Za-z0-9]+)*)?', fields[1])
            or any(not re.fullmatch(r'[A-Za-z0-9_.]+', field)
                   for field in [fields[0], *fields[2:]])):
        raise ValueError(f'invalid wheel filename {path.name!r}')
    return tuple(fields[:2])


def resource_rules(config):
    if not isinstance(config, dict) or set(config) - {'required', 'identical'}:
        raise ValueError('contract must contain only required and identical lists')
    lists = {}
    for key in ('required', 'identical'):
        values = config.get(key, [])
        if not isinstance(values, list) or len(values) > MAX_RULES:
            raise ValueError(f'{key} must be a list of up to {MAX_RULES} paths')
        paths = [checked_path(path) for path in values]
        if len(set(paths)) != len(paths):
            raise ValueError(f'{key} contains duplicate paths')
        lists[key] = set(paths)
    required = lists['required'] | lists['identical']
    if not 1 <= len(required) <= MAX_RULES:
        raise ValueError(f'contract needs between 1 and {MAX_RULES} unique paths')
    return sorted(required), sorted(lists['identical'])


def installed_members(wheel, stem):
    entries = {}
    archive_names = set()
    expected_dist = stem + '.dist-info'
    metadata = set()
    for info in wheel.infolist():
        name = checked_path(info.orig_filename.removesuffix('/'))
        if info.filename in archive_names:
            raise ValueError(f'duplicate ZIP entry {info.filename!r}')
        archive_names.add(info.filename)
        if info.is_dir():
            continue
        scheme, separator, relative = name.partition('/')
        if scheme == expected_dist and separator:
            metadata.add(relative)
        if scheme.endswith('.dist-info'):
            continue
        if scheme.endswith('.data'):
            area, slash, relative = relative.partition('/')
            if scheme != stem + '.data' or area not in ('purelib', 'platlib') or not slash:
                continue
            name = relative
        if name in entries:
            raise ValueError(f'more than one archive entry maps to installed path {name!r}')
        entries[name] = info
    if not {'WHEEL', 'METADATA', 'RECORD'} <= metadata:
        raise ValueError(f'missing wheel metadata for {stem!r}')
    return entries


def fingerprint(wheel, info):
    kind = stat.S_IFMT(info.external_attr >> 16)
    if kind not in (0, stat.S_IFREG):
        raise ValueError(f'resource is not a regular file: {info.orig_filename!r}')
    with wheel.open(info) as stream:
        data = stream.read(MAX_MEMBER + 1)
    if len(data) != info.file_size or len(data) > MAX_MEMBER:
        raise ValueError(f'invalid resource length: {info.orig_filename!r}')
    return hashlib.sha256(data).hexdigest()


def inspect(path, stem, required):
    with path.open('rb') as stream:
        stream.seek(0, 2)
        if stream.tell() > MAX_ARCHIVE:
            raise ValueError('wheel exceeds the 512 MiB archive limit')
        stream.seek(0)
        with zipfile.ZipFile(stream) as wheel:
            if len(wheel.infolist()) > 20_000:
                raise ValueError('wheel contains more than 20,000 entries')
            entries = installed_members(wheel, stem)
            selected = {name: entries[name] for name in required if name in entries}
            if (any(info.file_size > MAX_MEMBER for info in selected.values())
                    or sum(info.file_size for info in selected.values()) > MAX_RESOURCE_TOTAL):
                raise ValueError('selected resources exceed 16 MiB per file or 64 MiB per wheel')
            return {name: fingerprint(wheel, info) for name, info in selected.items()}


def check_wheels(paths, contract):
    required, identical = resource_rules(contract)
    paths = list(map(Path, paths))
    if not 1 <= len(paths) <= MAX_WHEELS:
        raise ValueError(f'provide between 1 and {MAX_WHEELS} wheels')
    names = [path.name for path in paths]
    if len(set(names)) != len(names):
        raise ValueError('wheel filenames must be distinct')
    identity = wheel_identity(paths[0])
    if any(wheel_identity(path) != identity for path in paths[1:]):
        raise ValueError('wheels must share a distribution and version in their filenames')
    if identical and len(paths) < 2:
        raise ValueError('identical rules need at least two wheels')

    results = {}
    for path in sorted(paths, key=lambda path: path.name):
        try:
            results[path.name] = inspect(path, '-'.join(identity), required)
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error) as exc:
            raise ValueError(f'{path.name!r}: {exc}') from exc
    missing = [{'wheel': name, 'paths': sorted(set(required) - set(resources))}
               for name, resources in results.items() if len(resources) < len(required)]
    differences = []
    for resource in identical:
        hashes = {}
        for name, resources in results.items():
            if resource in resources:
                hashes.setdefault(resources[resource], []).append(name)
        if len(hashes) > 1:
            differences.append({'path': resource, 'groups': [
                {'sha256': digest, 'wheels': wheels} for digest, wheels in sorted(hashes.items())
            ]})
    return {
        'format': 1, 'distribution': identity[0], 'version': identity[1],
        'wheels': list(results), 'required': required, 'identical': identical,
        'missing': missing, 'differences': differences, 'passed': not missing and not differences,
    }


def make_demo(directory, *, repaired=False, version='1.0'):
    """Write two installable synthetic wheels without a build dependency."""
    import base64
    import csv
    import io

    distribution = f'example_catalog-{version}'
    paths = []
    for build in (1, 2):
        wheel_path = Path(directory) / f'{distribution}-{build}-py3-none-any.whl'
        dist_info = distribution + '.dist-info/'
        members = {
            'example_catalog/__init__.py': b'"""Synthetic demo package."""\n',
            'example_catalog/data/catalog.json':
                b'{"synthetic":true,"edition":1}\n' if build == 1 or repaired
                else b'{"synthetic":true,"edition":2}\n',
            dist_info + 'METADATA':
                f'Metadata-Version: 2.1\nName: example-catalog\nVersion: {version}\n'.encode(),
            dist_info + 'WHEEL':
                f'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\nBuild: {build}\n'.encode(),
        }
        if build == 1 or repaired:
            members[distribution + '.data/purelib/example_catalog/skills/demo/SKILL.md'] = (
                b'# Synthetic example skill\n'
            )
        record_path = dist_info + 'RECORD'
        with zipfile.ZipFile(wheel_path, 'w', compression=zipfile.ZIP_DEFLATED) as wheel:
            record = io.StringIO()
            writer = csv.writer(record, lineterminator='\n')
            for name, data in members.items():
                wheel.writestr(name, data)
                digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')
                writer.writerow((name, 'sha256=' + digest, len(data)))
            writer.writerow((record_path, '', ''))
            wheel.writestr(record_path, record.getvalue())
        paths.append(wheel_path)
    return paths, {
        'required': ['example_catalog/skills/demo/SKILL.md'],
        'identical': ['example_catalog/data/catalog.json'],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    check = commands.add_parser('check', help='compare one or more local wheels')
    check.add_argument('--contract', type=Path, required=True)
    check.add_argument('wheels', nargs='+', type=Path)
    demo = commands.add_parser('demo', help='run an intentionally failing synthetic comparison')
    for command in (check, demo):
        command.add_argument('--json', action='store_true', help='emit a machine-readable report')
    args = parser.parse_args()

    try:
        if args.command == 'demo':
            with tempfile.TemporaryDirectory() as tmp:
                paths, contract = make_demo(tmp)
                report = {'synthetic': True, **check_wheels(paths, contract)}
        else:
            with args.contract.open('rb') as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError('contract exceeds 64 KiB')
            report = check_wheels(args.wheels, json.loads(raw.decode('utf-8-sig')))
    except (ValueError, OSError, RecursionError) as exc:
        message = ''.join(c if c.isprintable() else ' ' for c in str(exc))
        print(f'wheel-resource-check: {message}', file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        if report.get('synthetic'):
            print('Synthetic wheel comparison')
        outcome = 'PASS' if report['passed'] else 'FAIL'
        print(f"{outcome} | {len(report['wheels'])} wheels | {len(report['required'])} required paths")
        for row in report['missing']:
            for name in row['paths']:
                print(f"  MISSING {name} in {row['wheel']}")
        for row in report['differences']:
            builds = ' vs '.join(', '.join(group['wheels']) for group in row['groups'])
            print(f"  DIFFERS {row['path']} ({builds})")
    return 0 if report['passed'] or args.command == 'demo' else 1


if __name__ == '__main__':
    sys.exit(main())
