import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from studytools import lab


EXAMPLE = Path(lab.__file__).parent / "examples/lab"


class PlotLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_svg = False
        self.links = []
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "svg":
            self.in_svg = True
        if tag == "a" and self.in_svg:
            self.links.append(attrs["href"])
        if "id" in attrs:
            self.ids.add(attrs["id"])

    def handle_endtag(self, tag):
        if tag == "svg":
            self.in_svg = False


class TestLab(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # Arbitrary filenames must survive replay from canonical bundle inputs.
        self.csv = self.root / "load readings.csv"
        self.method = self.root / "experiment method.json"
        self.csv.write_bytes((EXAMPLE / "readings.csv").read_bytes())
        self.method.write_bytes((EXAMPLE / "method.json").read_bytes())

    def test_demo_units_fits_and_lineage(self):
        r = lab.analyze(self.csv, self.method)
        self.assertTrue(r["synthetic"])
        self.assertEqual(r["inputs"]["readings"]["sha256"], hashlib.sha256(self.csv.read_bytes()).hexdigest())
        self.assertEqual([w["trial"] for w in r["warnings"]], ["T04"])
        self.assertEqual(r["warnings"][0]["source"]["line"], 5)
        self.assertEqual(r["rows"][3]["deflection_m"], 0.006)
        self.assertAlmostEqual(r["fits"]["all_usable"]["slope_m_per_N"], 0.002382857142857143)
        self.assertAlmostEqual(r["fits"]["included"]["slope_m_per_N"], 0.002002702702702703)
        self.assertNotIn("T05", r["fits"]["included"]["trials"])
        self.assertIn("T05", r["fits"]["all_usable"]["trials"])
        log = [e for e in r["transformations"] if e["action"] == "exclude_from_primary_fit"]
        self.assertEqual(log[0]["decision_source"]["field"], ["exclusions", "T05"])
        self.assertIn("slipped", log[0]["reason"])
        self.assertEqual(len(r["transformations"]), 13)

    def test_incompatible_dimensions_and_nonfinite_rows_stay_visible(self):
        self.csv.write_text(self.csv.read_text().replace("T04,3,N,0.0060,m", "T04,3,N,0.0060,N")
                            .replace("T03,2,N", "T03,nan,N"))
        r = lab.analyze(self.csv, self.method)
        self.assertEqual(r["fits"]["all_usable"]["n"], 4)
        self.assertEqual(r["fits"]["included"]["n"], 3)
        self.assertIn("expected length", r["rows"][3]["issues"][0])
        self.assertIsNone(r["rows"][3]["deflection_m"])
        self.assertEqual(r["rows"][2]["status"], "unusable")
        json.dumps(r, allow_nan=False)

    def test_csv_multiline_tracks_physical_lines(self):
        self.csv.write_text(self.csv.read_text().replace("T01,", '\n"T\n01",'))
        r = lab.analyze(self.csv, self.method)
        self.assertEqual((r["rows"][0]["source"]["line"], r["rows"][0]["source"]["end_line"]), (3, 4))
        self.assertEqual(r["rows"][1]["source"]["line"], 5)

    def test_ambiguous_exclusions_rejected(self):
        spec = json.loads(self.method.read_text())
        for exclusions, message in (({"T05": " "}, "reason"), ({"T99": "slipped"}, "unknown trial")):
            with self.subTest(exclusions=exclusions):
                self.method.write_text(json.dumps({**spec, "exclusions": exclusions}))
                with self.assertRaisesRegex(ValueError, message):
                    lab.analyze(self.csv, self.method)
        self.method.write_text(json.dumps(spec))
        self.csv.write_text(self.csv.read_text().replace("T06", "T05"))
        with self.assertRaisesRegex(ValueError, "unique"):
            lab.analyze(self.csv, self.method)

    def test_graph_and_replay_offline(self):
        destination = self.root / "portable"
        r = lab.export(self.csv, self.method, destination)
        lab.export(self.csv, self.method, destination)
        self.assertEqual(Path(r["report_path"]), destination / "report.html")
        page = PlotLinks()
        page.feed(Path(r["report_path"]).read_text())
        self.assertEqual(page.links, [f"#row-{i}" for i in range(2, 8)])
        self.assertTrue(all(link[1:] in page.ids for link in page.links))
        self.csv.unlink()
        self.method.unlink()
        cmd = [sys.executable, "-I", "-S", "regenerate.py", "rebuilt"]
        subprocess.run(cmd, cwd=destination, check=True, capture_output=True)
        for item in ("report.html", "analysis.json", "manifest.json", "regenerate.py"):
            self.assertEqual((destination / item).read_bytes(), (destination / "rebuilt" / item).read_bytes())
        with (destination / "inputs/readings.csv").open("ab") as stream:
            stream.write(b"\n")
        outcome = subprocess.run(cmd, cwd=destination, capture_output=True, text=True)
        self.assertNotEqual(outcome.returncode, 0)
        self.assertIn("SHA-256 mismatch", outcome.stderr)

    def test_keeps_existing_destination_and_escapes_markup(self):
        bundle = self.root / "bundle"
        bundle.mkdir()
        self.csv.write_text(self.csv.read_text().replace("T01", "<script>alert(1)</script>"))
        lab.export(self.csv, self.method, bundle)
        self.assertNotIn("<script>", (bundle / "report.html").read_text())
        (bundle / "report.html").write_text("teacher annotations")
        with self.assertRaisesRegex(ValueError, "different files"):
            lab.export(self.csv, self.method, bundle)
        self.assertEqual((bundle / "report.html").read_text(), "teacher annotations")

    def test_fit_reports_identical_loads_and_constant_deflection(self):
        for row_y, expected in (([0.1, 0.3], "different loads"), ([0.1, 0.1], None)):
            with self.subTest(expected=expected):
                x = [0, 0] if expected else [0, 1]
                rows = [{"load_N": a, "deflection_m": b, "trial": str(i)}
                        for i, (a, b) in enumerate(zip(x, row_y))]
                fit = lab._fit(rows)
                if expected:
                    self.assertIn(expected, fit["unavailable_reason"])
                else:
                    self.assertEqual(fit["slope_m_per_N"], 0)
                    self.assertIsNone(fit["r_squared"])
