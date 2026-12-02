"""Download the official Peppol BIS Billing 3.0 validation rules and compile
them to XSLT, for tests/unit/test_peppol_rules.py.

    pip install saxonche
    python tests/peppol/fetch_rules.py

The rules are not stored in this repository: the CEN EN 16931 Schematron is
licensed under the EUPL 1.2 and the Peppol rules are OpenPeppol's. This
script fetches pinned versions into tests/peppol/.cache (git-ignored) and
compiles each .sch with the ISO Schematron reference skeleton (Saxon HE).
Bump the pins below when OpenPeppol publishes a new release.
"""

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / ".cache"

SOURCES = {
	# OpenPEPPOL/peppol-bis-invoice-3, November 2026 release (BIS 3.0.20 rules, CEN 1.3.17)
	"peppol-bis-invoice-3": (
		"https://github.com/OpenPEPPOL/peppol-bis-invoice-3.git",
		"35f81dfd97a01043af84e4c546686fd6ff824877",
	),
	# ISO Schematron reference implementation (the XSLT skeleton)
	"schematron": (
		"https://github.com/Schematron/schematron.git",
		"77dcd36c53d12ed786c144ece3b2af7694abdc56",
	),
}

RULESETS = ("CEN-EN16931-UBL", "PEPPOL-EN16931-UBL")
SKELETON_STEPS = ("iso_dsdl_include.xsl", "iso_abstract_expand.xsl", "iso_svrl_for_xslt2.xsl")


def checkout(name, url, commit):
	target = CACHE / "src" / name
	if (target / ".git").exists():
		head = subprocess.run(
			["git", "-C", str(target), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
		).stdout.strip()
		if head == commit:
			return target
		shutil.rmtree(target)
	target.mkdir(parents=True)
	git = ["git", "-C", str(target)]
	subprocess.run([*git, "init", "-q"], check=True)
	subprocess.run([*git, "fetch", "-q", "--depth", "1", url, commit], check=True)
	subprocess.run([*git, "checkout", "-q", "FETCH_HEAD"], check=True)
	return target


def compile_schematron(skeleton_dir, sch_path, out_path):
	from saxonche import PySaxonProcessor

	with PySaxonProcessor(license=False) as proc:
		xslt = proc.new_xslt30_processor()
		node = proc.parse_xml(xml_file_name=str(sch_path))
		for step in SKELETON_STEPS:
			executable = xslt.compile_stylesheet(stylesheet_file=str(skeleton_dir / step))
			executable.set_cwd(str(sch_path.parent))
			node = proc.parse_xml(xml_text=executable.transform_to_string(xdm_node=node))
		out_path.write_text(str(node), encoding="utf-8")


def main():
	bis = checkout("peppol-bis-invoice-3", *SOURCES["peppol-bis-invoice-3"])
	iso = checkout("schematron", *SOURCES["schematron"])
	skeleton = iso / "trunk" / "schematron" / "code"
	for name in RULESETS:
		out = CACHE / f"{name}.xsl"
		compile_schematron(skeleton, bis / "rules" / "sch" / f"{name}.sch", out)
		print(f"compiled {out.relative_to(HERE.parent.parent)}")


if __name__ == "__main__":
	sys.exit(main())
