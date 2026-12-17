"""Frappe Cloud's pre-build checks, run on this repository before a deploy does.

Frappe Cloud checks every app before it builds a bench image: frappe/agent, `agent/builder.py`
(`ImageBuilder._validate`) and `agent/build_utils/validations.py`. A failed check stops the deploy with
"Validation Failed: Incompatible Node version" (or Python, or app version). `check` runs the same checks, with
the same library (semantic_version) and the same comparison, against the versions it is given.

The pre-build checks read only this app's own files. The build that follows runs
`yarn install --frozen-lockfile` and `yarn build` (frappe/frappe `esbuild/esbuild.js`, run_build_command_for_apps),
and Yarn refuses any package in yarn.lock whose own `engines.node` leaves out the bench's Node: that is how the
deploy of 16 Dec 2026 failed ("nopt@10.0.1: The engine "node" is incompatible with this module. Expected version
"^22.22.2 || ^24.15.0 || >=26.0.0". Got "24.12.0""). Only a build on the lowest Node the app declares shows that,
so `check` also makes sure every package.json declares the same single lower bound, and `matrix` gives CI that
Node to build on, next to the one Frappe Cloud gives a new Version 16 bench group.

	pip install semantic-version
	python .github/helper/frappe_cloud_preflight.py check --node 24.12.0 --python 3.14 --frappe 16.0.0
	python .github/helper/frappe_cloud_preflight.py matrix
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
from pathlib import Path

import semantic_version as sv

ROOT = Path(__file__).resolve().parents[2]
# A fresh clone, as Frappe Cloud makes, has no installed packages
SKIP_DIRS = {"node_modules", ".git"}
FLOOR = re.compile(r"^>=\s*(\d+\.\d+\.\d+)$")

# Frappe Cloud's dependency versions for a new bench group, and the newest Frappe 16
PRESS_VERSIONS = "https://raw.githubusercontent.com/frappe/press/master/press/fixtures/frappe_version.json"
FRAPPE_INIT = "https://raw.githubusercontent.com/frappe/frappe/version-16/frappe/__init__.py"


def check_version(actual: str, expected: str) -> bool:
	"""agent/builder.py ImageBuilder.check_version, unchanged."""
	# Python version mentions on press dont mention the patch version.
	if actual.count(".") == 1:
		actual += ".0"

	sv_actual = sv.Version(actual)
	try:
		sv_expected = sv.SimpleSpec(expected)
	except ValueError:
		sv_expected = sv.NpmSpec(expected)

	return sv_actual in sv_expected


def package_manager_files(repo: Path) -> tuple[Path | None, list[Path]]:
	"""agent/build_utils/validations.py: pyproject.toml and every package.json, at the root and one level down."""
	pyproject, package_jsons = None, []
	for p in sorted(repo.iterdir()):
		if p.name == "pyproject.toml":
			pyproject = p
		elif p.name == "package.json":
			package_jsons.append(p)
		if p.is_dir() and p.name not in SKIP_DIRS:
			package_jsons.extend(sorted(c for c in p.iterdir() if c.name == "package.json"))
	return pyproject, package_jsons


def load(repo: Path) -> tuple[dict, dict[Path, dict]]:
	pyproject_path, package_json_paths = package_manager_files(repo)
	if pyproject_path is None:
		raise Failure("No python dependency file found: the app has no pyproject.toml")
	try:
		pyproject = tomllib.loads(pyproject_path.read_text())
	except tomllib.TOMLDecodeError as e:
		raise Failure(f"App has invalid pyproject.toml file: {e}") from e

	package_jsons = {}
	for path in package_json_paths:
		try:
			package_jsons[path] = json.loads(path.read_text())
		except json.JSONDecodeError as e:
			raise Failure(f"App has invalid package.json file: {path.relative_to(repo)}: {e}") from e
	return pyproject, package_jsons


class Failure(Exception):
	pass


def node_floor(package_jsons: dict[Path, dict]) -> str:
	"""The lowest Node the app declares. Every package.json must say the same `>=X.Y.Z`: Frappe Cloud checks each
	one, and CI builds on exactly that version, so a lower bound anywhere else would go untested."""
	declared = {path: (pj.get("engines") or {}).get("node") for path, pj in package_jsons.items()}
	ranges = set(declared.values())
	listing = ", ".join(f"{path.relative_to(ROOT)}: {node!r}" for path, node in declared.items())
	if len(ranges) != 1 or None in ranges:
		raise Failure(f"Every package.json must declare the same engines.node ({listing})")
	(declared_range,) = ranges
	if not (match := FLOOR.match(declared_range)):
		raise Failure(
			f'engines.node must be one lower bound such as ">=24.0.0", so CI can build on it ({listing})'
		)
	return match[1]


def meets(ok: bool) -> str:
	return "meets" if ok else "does not meet"


def check(args) -> list[str]:
	pyproject, package_jsons = load(ROOT)
	failures = []

	def expect(ok: bool, message: str):
		print(("ok    " if ok else "FAIL  ") + message)
		if not ok:
			failures.append(message)

	# ImageBuilder._validate_python_requirement
	requires_python = pyproject.get("project", {}).get("requires-python")
	ok = requires_python is None or check_version(args.python, requires_python)
	expect(ok, f"Python {args.python} {meets(ok)} requires-python {requires_python!r} (pyproject.toml)")

	# ImageBuilder._validate_node_requirement: every package.json
	node = args.node.removeprefix("v")
	for path, pj in package_jsons.items():
		expected = (pj.get("engines") or {}).get("node")
		ok = expected is None or check_version(node, expected)
		expect(ok, f"Node {node} {meets(ok)} engines.node {expected!r} ({path.relative_to(ROOT)})")

	# ImageBuilder._validate_frappe_dependencies: an optional app is held to its range only when the bench has it
	bench = pyproject.get("tool", {}).get("bench", {})
	for table in ("frappe-dependencies", "optional-frappe-dependencies"):
		for app, expected in (bench.get(table) or {}).items():
			if app != "frappe":
				print(f"skip  {app} {expected!r} ([tool.bench.{table}]): only Frappe's version is given")
				continue
			for actual in args.frappe:
				ok = sv.Version(actual) in sv.SimpleSpec(expected)
				expect(ok, f"Frappe {actual} {meets(ok)} {expected!r} ([tool.bench.{table}])")

	# ImageBuilder._validate_repositories: check_python_syntax compiles the whole app
	with tempfile.TemporaryDirectory() as pycache:
		proc = subprocess.run(
			[sys.executable, "-m", "compileall", "-q", "-o", "0", "-x", r"[\\/]node_modules[\\/]", str(ROOT)],
			check=False,
			capture_output=True,
			text=True,
			env={**os.environ, "PYTHONPYCACHEPREFIX": pycache},
		)
	if proc.returncode:
		expect(False, "A Python file does not compile:\n" + (proc.stdout or proc.stderr))
	else:
		expect(True, "Every Python file compiles")

	# Not a Frappe Cloud check: the lower bound CI builds on (see the module docstring)
	try:
		expect(
			True,
			f"Every package.json declares Node {node_floor(package_jsons)} or later, the Node CI builds on",
		)
	except Failure as e:
		expect(False, str(e))

	return failures


def fetch(url: str) -> str:
	with urllib.request.urlopen(url, timeout=30) as response:
		return response.read().decode()


def matrix(_args) -> dict:
	"""The versions to check and build on: the app's lowest Node and Frappe Cloud's Node for a new Version 16
	group; Frappe 16.0.0 and the newest Frappe 16."""
	_, package_jsons = load(ROOT)
	nodes = [node_floor(package_jsons)]
	python = "3.14"
	frappes = ["16.0.0"]

	try:
		for version in json.loads(fetch(PRESS_VERSIONS)):
			if version.get("name") == "Version 16":
				deps = {d["dependency"]: d["version"] for d in version.get("dependencies", [])}
				nodes.append(deps["NODE_VERSION"])
				python = deps.get("PYTHON_VERSION", python)
	except (OSError, ValueError, KeyError, TypeError) as e:
		# a network or format error must not stop the build on the floor Node
		print(f"::warning::Frappe Cloud's Version 16 dependencies could not be read ({e!r})", file=sys.stderr)

	try:
		frappes.append(re.search(r'__version__\s*=\s*"([^"]+)"', fetch(FRAPPE_INIT))[1])
	except (OSError, TypeError) as e:
		print(f"::warning::The newest Frappe 16 version could not be read ({e!r})", file=sys.stderr)

	return {"node": list(dict.fromkeys(nodes)), "python": python, "frappe": list(dict.fromkeys(frappes))}


def main() -> int:
	parser = argparse.ArgumentParser(
		description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
	)
	commands = parser.add_subparsers(dest="command", required=True)
	c = commands.add_parser("check", help="run Frappe Cloud's pre-build checks against these versions")
	c.add_argument("--node", required=True, help="the bench's Node, for example 24.12.0 or $(node -v)")
	c.add_argument("--python", required=True, help="the bench's Python, for example 3.14")
	c.add_argument(
		"--frappe", action="append", required=True, help="a Frappe version the bench may have; repeat"
	)
	commands.add_parser("matrix", help="print the versions CI checks and builds on, as JSON")
	args = parser.parse_args()

	try:
		if args.command == "matrix":
			print(json.dumps(matrix(args)))
			return 0
		failures = check(args)
	except Failure as e:
		failures = [str(e)]
		print("FAIL  " + str(e))

	for failure in failures:
		# a GitHub annotation, so the reason shows on the pull request
		print("::error title=Frappe Cloud would refuse this deploy::" + failure.replace("\n", "%0A"))
	return 1 if failures else 0


if __name__ == "__main__":
	sys.exit(main())
