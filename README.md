# Wheel Resource Check

**Catch missing Python package data before publishing a wheel.** Require exact installed paths across every wheel you built, and check that shared resources have the same bytes across build variants.

Editable installs can read files from the source checkout even when the wheel omits them. Check the artifacts you plan to ship.

## Try the demo

Download [wheel_resource_check.py](https://github.com/4onv/wheel-resource-check/releases/latest/download/wheel_resource_check.py) and run it with Python 3.11 or later. The script needs only the standard library.

```sh
python wheel_resource_check.py demo
```

The synthetic demo produces two installable wheels. One is missing `example_catalog/skills/demo/SKILL.md` and carries different bytes at `example_catalog/data/catalog.json`. The report names the affected wheel and groups the differing variants by SHA-256. Use `demo --json` for a machine-readable sample.

## Check your build

Save a contract as `wheel-resources.json`. Paths are relative to the library install root and use forward slashes.

```json
{
  "required": ["my_package/templates/default.html"],
  "identical": ["my_package/schemas/catalog.json"]
}
```

List the artifact paths explicitly. This example compares two platform wheels for the same package and version.

```sh
python wheel_resource_check.py check --contract wheel-resources.json dist/my_package-1.4.0-cp311-cp311-manylinux_2_28_x86_64.whl dist/my_package-1.4.0-cp311-cp311-win_amd64.whl
```

- `required` checks presence in every supplied wheel. It works with a single wheel.
- `identical` also requires presence and compares file contents. It needs at least two wheels. Exact byte equality includes line endings and whitespace.
- `--json` returns format version 1 with missing paths and differences grouped by hash. Input paths are reported using wheel filenames.

Wheel filenames must have the same distribution and version text. Versions with an epoch or a local build label, such as `2!1.0+cpu`, are accepted.

Exit **0** means the contract passed, **1** means required paths are missing or differ, and **2** means the inputs are invalid or unreadable. The illustrative `demo` exits 0 after reporting its simulated release failure.

## Scope

The check reads ZIP members in place. It recognizes wheel library paths at the archive root and under the wheel's `.data/purelib` or `.data/platlib` directory. Matching is case-sensitive and exact. Pass all relevant wheels explicitly. The check covers up to 32 wheels, 256 declared paths, and 20,000 archive entries per wheel. Each wheel is limited to 512 MiB. Checked resources are limited to 16 MiB each and 64 MiB total per wheel.

This checks resource presence and byte parity. It leaves full wheel validation, `RECORD` verification, import testing, and platform selection to packaging tools. Pair it with an isolated install smoke test for runtime behavior. [Wheel specification](https://packaging.python.org/en/latest/specifications/binary-distribution-format/) · [Research and alternatives](docs/research-2026-12-01.md)

## Run the tests

```sh
python -m unittest discover -s tests -v
python -m tests.installed_smoke
```

The smoke test uses pip to install the bundled synthetic wheels offline in temporary directories and compares what `importlib.resources` sees with the audit.
