"""Import every module of the app on a site, the way frappe/insights' compatibility matrix does.

The tests import the modules they cover. A Frappe API that an older Frappe 16 lacks, or a name moved in a later
one, fails only when the module that uses it is imported, and on a site that takes down every endpoint and hook in
that module. Run from the bench's sites folder with the bench's Python:

	cd ~/frappe-bench/sites && ../env/bin/python ../apps/benchpress_scheduler/.github/helper/import_modules.py test_site
"""

import importlib
import sys
from pathlib import Path

import frappe

APP = "benchpress_scheduler"
SKIP_PARTS = {"tests", "public", "node_modules", "__pycache__"}


def main(site: str) -> int:
	frappe.init(site, sites_path=".")
	frappe.connect()
	try:
		root = Path(importlib.import_module(APP).__file__).parent
		failures, count = [], 0
		for path in sorted(root.rglob("*.py")):
			relative = path.relative_to(root.parent).with_suffix("")
			if any(part in SKIP_PARTS or part.startswith("test_") for part in relative.parts):
				continue
			module = ".".join(relative.parts).removesuffix(".__init__")
			count += 1
			try:
				importlib.import_module(module)
			except Exception as e:  # any error at import breaks that module on a site
				failures.append(f"{module}: {e!r}")
	finally:
		frappe.destroy()

	print(f"Imported {count - len(failures)} of {count} modules on Frappe {frappe.__version__}")
	if failures:
		print("Modules that fail to import:", *failures, sep="\n")
		for failure in failures:
			print(f"::error title=Module fails to import on Frappe {frappe.__version__}::{failure}")
		return 1
	return 0


if __name__ == "__main__":
	sys.exit(main(sys.argv[1]))
