"""Run the compiled Peppol BIS 3.0 rules (see fetch_rules.py) on a UBL document."""

import os
import re
from functools import lru_cache
from pathlib import Path

import pytest

from tests.peppol.fetch_rules import CACHE, RULESETS

FAILED_ASSERT = re.compile(
	r"<svrl:failed-assert\b(?P<attrs>[^>]*)>.*?<svrl:text>(?P<text>.*?)</svrl:text>", re.S
)
ATTR = re.compile(r'(\w+)="([^"]*)"')


def _compiled_rules():
	paths = [CACHE / f"{name}.xsl" for name in RULESETS]
	missing = [p for p in paths if not p.exists()]
	if missing:
		message = "Peppol rules not compiled; run: python tests/peppol/fetch_rules.py"
		if os.environ.get("EINVOICE_REQUIRE_PEPPOL_RULES"):
			pytest.fail(message)
		pytest.skip(message)
	return paths


@lru_cache(maxsize=1)
def _executables(paths):
	from saxonche import PySaxonProcessor

	proc = PySaxonProcessor(license=False)
	xslt = proc.new_xslt30_processor()
	return proc, [(Path(p).stem, xslt.compile_stylesheet(stylesheet_file=str(p))) for p in paths]


def validate(xml_bytes):
	"""All failed assertions as dicts: ruleset, id, flag ('fatal' / 'warning'), text."""
	pytest.importorskip("saxonche")
	proc, executables = _executables(tuple(str(p) for p in _compiled_rules()))
	document = proc.parse_xml(xml_text=xml_bytes.decode("utf-8"))
	failures = []
	for ruleset, executable in executables:
		svrl = executable.transform_to_string(xdm_node=document)
		for match in FAILED_ASSERT.finditer(svrl):
			attrs = dict(ATTR.findall(match["attrs"]))
			failures.append(
				{
					"ruleset": ruleset,
					"id": attrs.get("id"),
					"flag": attrs.get("flag", "fatal"),
					"location": attrs.get("location"),
					"text": " ".join(match["text"].split()),
				}
			)
	return failures


def fatal(xml_bytes):
	return [f for f in validate(xml_bytes) if f["flag"] == "fatal"]
