"""Expected sites expose entirely absent measurements without inventing data."""

import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ExpectedSites(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.input = self.folder / "input.csv"
        self.rows = [
            ["2026-01", "Demo Cafe", "electricity", "0", "kWh"],
            ["2026-01", "Demo Cafe", "water", "2.5", "m3"],
            ["2026-02", "Demo Cafe", "electricity", "12.5", "kWh"],
        ]
        self.write(self.rows)

    def write(self, rows):
        with self.input.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["month", "site", "metric", "amount", "unit"])
            writer.writerows(rows)

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, str(ROOT / "resource_ledger.py"), str(self.input), *args],
            capture_output=True, encoding="utf-8", timeout=10, check=False,
        )

    def report(self, *args):
        run = self.cli(*args)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stderr, "")
        return json.loads(run.stdout)

    def test_absent_site_has_missing_measurements(self):
        baseline = self.report()
        report = self.report("--expect-site", "Demo Annex")
        self.assertEqual(report["known_sites"], ["Demo Annex", "Demo Cafe"])
        self.assertEqual(report["source_record_count"], 3)
        self.assertEqual(report["months"], ["2026-01", "2026-02"])
        self.assertIn("expected sites", report["scope"])
        missing = [p for p in report["periods"] if p["site"] == "Demo Annex"]
        self.assertEqual(len(missing), 2)
        for period in missing:
            self.assertIsNone(period["activity_count"])
            self.assertIsNone(period["activity_unit"])
            for metric in period["metrics"].values():
                self.assertIsNone(metric["amount"])
                self.assertIsNone(metric["normalized_amount"])
                self.assertEqual(metric["normalization_reason"], "missing_measurement")
        observed = [p for p in report["periods"] if p["site"] == "Demo Cafe"]
        self.assertEqual(observed, baseline["periods"])
        for before, after in zip(baseline["monthly_recorded_totals"],
                                 report["monthly_recorded_totals"]):
            for name, total in after["metrics"].items():
                self.assertEqual(total["recorded_total"], before["metrics"][name]["recorded_total"])
                self.assertEqual(total["reporting_sites"], before["metrics"][name]["reporting_sites"])
                self.assertIn("Demo Annex", total["missing_sites"])
                self.assertEqual(total["coverage"], "partial_for_known_sites")

    def test_recorded_zero_and_explicit_window_keep_their_meaning(self):
        report = self.report("--expect-site", "Demo Annex", "--period", "2025-12", "2026-03")
        self.assertEqual(report["months"], ["2025-12", "2026-01", "2026-02", "2026-03"])
        self.assertEqual(len(report["periods"]), 8)
        zero = next(p for p in report["periods"]
                    if p["site"] == "Demo Cafe" and p["month"] == "2026-01")
        self.assertEqual(zero["metrics"]["electricity"]["amount"], "0")
        for total in (report["monthly_recorded_totals"][0],
                      report["monthly_recorded_totals"][-1]):
            for metric in total["metrics"].values():
                self.assertIsNone(metric["recorded_total"])
                self.assertEqual(metric["reporting_sites"], 0)
                self.assertEqual(metric["missing_sites"], ["Demo Annex", "Demo Cafe"])

    def test_repeated_or_observed_expected_sites_do_not_inflate_the_report(self):
        once = self.cli("--expect-site", "Demo Annex")
        repeated = self.cli("--expect-site", "Demo Annex", "--expect-site", "Demo Annex",
                            "--expect-site", "Demo Cafe")
        self.assertEqual(once.returncode, 0, once.stderr)
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertEqual(repeated.stdout, once.stdout)

    def test_record_and_expected_site_order_do_not_change_output(self):
        first = self.cli("--expect-site", "Z Demo", "--expect-site", "A Demo")
        self.write(list(reversed(self.rows)))
        second = self.cli("--expect-site", "A Demo", "--expect-site", "Z Demo")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(first.stdout, second.stdout)

    def test_invalid_expected_sites_preserve_existing_output(self):
        output = self.folder / "report.json"
        output.write_bytes(b"PREVIOUS REPORT")
        for site in ("", " Demo", "Demo ", "x" * 101, "Demo\nAnnex", "Demo\u202eAnnex"):
            with self.subTest(site=site):
                run = self.cli("--expect-site", site, "--output", str(output))
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertIn("validation error", run.stderr)
                self.assertEqual(run.stdout, "")
                self.assertEqual(output.read_bytes(), b"PREVIOUS REPORT")

    def test_expected_sites_obey_the_expanded_report_limit(self):
        output = self.folder / "report.json"
        output.write_bytes(b"PREVIOUS REPORT")
        args = ["--period", "2000-01", "2099-12", "--output", str(output)]
        for index in range(17):
            args.extend(["--expect-site", f"Demo {index}"])
        run = self.cli(*args)
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertIn("expanded site/month report", run.stderr)
        self.assertEqual(run.stdout, "")
        self.assertEqual(output.read_bytes(), b"PREVIOUS REPORT")

    def test_header_only_input_remains_invalid_with_expected_sites(self):
        self.write([])
        output = self.folder / "report.json"
        output.write_bytes(b"PREVIOUS REPORT")
        for period in ([], ["--period", "2026-01", "2026-03"]):
            with self.subTest(period=period):
                run = self.cli("--expect-site", "Demo Annex", *period, "--output", str(output))
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertIn("input has no data records", run.stderr)
                self.assertEqual(run.stdout, "")
                self.assertEqual(output.read_bytes(), b"PREVIOUS REPORT")

    def test_unicode_expected_site_is_escaped_in_markdown(self):
        site = "İzmir [Annex]|~"
        run = self.cli("--expect-site", site, "--format", "markdown")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("İzmir \\[Annex\\]\\|\\~", run.stdout)
        report = self.report("--expect-site", site)
        self.assertIn(site, report["known_sites"])
